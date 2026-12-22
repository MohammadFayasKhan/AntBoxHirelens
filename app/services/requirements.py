"""Deterministic parser for partner requirements across JD, email, Slack, and calls.

Every extracted eligibility rule keeps its exact source clause and character offsets so
nothing is invented or silently overwritten. When clauses conflict (such as REQ-04's
CGPA policy or REQ-06's work arrangement) or critical eligibility fields are missing,
the parser emits ``needs_clarification=True`` with exactly one targeted question.
"""

from __future__ import annotations

import re
from datetime import date

from app.ingestion.parsers import sha256_bytes
from app.models.shortlist import (
    NormalizedRequirement,
    RequirementClause,
    RequirementContradiction,
    RequirementDocType,
)

# Default cohort year used when a requirement mentions a month and day without a year
# (for example "18 January" or "First of February" in a December 2026 intake pack).
DEFAULT_COHORT_YEAR = 2027

MONTH_NAME_MAP: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

ORDINAL_WORDS: dict[str, int] = {
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
}

MONTH_PATTERN = (
    r"january|jan|february|feb|march|mar|april|apr|may|june|jun|"
    r"july|jul|august|aug|september|sept|sep|october|oct|november|nov|december|dec"
)

# Regexes for CGPA cutoffs and explicit "no CGPA filter" statements.
CGPA_CUTOFF_RE = re.compile(
    r"(?:minimum\s+)?cgpa\s*(?:of|>=|:)?\s*(\d+(?:\.\d+)?)\s*(?:\+|or\s+above|and\s+above)?",
    re.IGNORECASE,
)
CGPA_NO_FILTER_RE = re.compile(
    r"(?:don't|do\s+not)\s+filter\s+on\s+grades[^\n]*|"
    r"whatever\s+their\s+cgpa[^\n]*|"
    r"no\s+cgpa\s+(?:cutoff|filter|requirement)[^\n]*",
    re.IGNORECASE,
)

# Regexes for work arrangement and city extraction.
REMOTE_CLAUSE_RE = re.compile(
    r"work\s+remote[^\n]*|"
    r"remote\s+(?:is\s+)?(?:completely\s+)?(?:ok|okay|fine|allowed|only)[^\n]*|"
    r"don't\s+limit\s+yourself\s+to\s+one\s+city[^\n]*",
    re.IGNORECASE,
)
ONSITE_CITY_RE = re.compile(
    r"(?:on[\s-]?site|in[\s-]?office|sit\s+with\s+our\s+team)(?:\s+in)?\s+([A-Z][a-zA-Z]+)",
    re.IGNORECASE,
)
# Words that commonly follow "on-site" when no city name is actually given (e.g. EC-36).
_NON_CITY_FOLLOWERS = frozenset(
    {
        "required",
        "mandatory",
        "only",
        "preferred",
        "role",
        "work",
        "position",
        "internship",
        "team",
        "office",
        "mode",
        "expected",
        "strictly",
        "full",
        "is",
        "at",
        "from",
        "for",
        "with",
        "by",
        "the",
        "and",
        "or",
        "but",
    }
)
HYBRID_CITY_RE = re.compile(r"hybrid\s+in\s+([A-Z][a-zA-Z]+)", re.IGNORECASE)
HYBRID_ONLY_RE = re.compile(r"\bhybrid\b[^\n]*", re.IGNORECASE)
ONSITE_ONLY_RE = re.compile(r"\b(?:on[\s-]?site|in[\s-]?office)\b[^\n]*", re.IGNORECASE)

# Date extraction regexes (ISO, DD Month YYYY, DD Month, Month DD, and "First of Month").
ISO_DATE_RE = re.compile(r"\b(20\d{2})-(\d{2})-(\d{2})\b")
DAY_MONTH_YEAR_RE = re.compile(
    rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_PATTERN})\s+(20\d{{2}})\b",
    re.IGNORECASE,
)
START_LINE_RE = re.compile(
    r"(?:start(?:\s+date)?|available\s+to\s+start\s+by|joining\s+date|start\s+by)[^\n]*",
    re.IGNORECASE,
)
DAY_MONTH_RE = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+({MONTH_PATTERN})\b", re.IGNORECASE)
ORDINAL_MONTH_RE = re.compile(
    rf"\b(first|second|third|fourth|fifth)\s+of\s+({MONTH_PATTERN})\b",
    re.IGNORECASE,
)
EMAIL_HEADER_DATE_RE = re.compile(r"^Date:\s*.*?(20\d{2})\b", re.MULTILINE | re.IGNORECASE)

BATCH_CONTEXT_RE = re.compile(r"[^\n]*\bbatch\b[^\n]*|\b(?:202[4-9]|203[0-5])\s*(?:or|/|,)\s*(?:202[4-9]|203[0-5])\b", re.IGNORECASE)
BATCH_YEAR_RE = re.compile(r"\b(202[4-9]|203[0-5])\b")


def _make_clause(
    field_name: str,
    raw_text: str,
    start: int,
    end: int,
    source_doc_id: str,
) -> RequirementClause:
    """Create a trimmed ``RequirementClause`` whose offsets match ``raw_text`` verbatim."""
    raw_slice = raw_text[start:end]
    left_trim = len(raw_slice) - len(raw_slice.lstrip())
    right_trim = len(raw_slice) - len(raw_slice.rstrip())
    adj_start = start + left_trim
    adj_end = end - right_trim
    quote = raw_text[adj_start:adj_end]
    return RequirementClause(
        field_name=field_name,
        quote=quote,
        start_char=adj_start,
        end_char=adj_end,
        source_doc_id=source_doc_id,
    )


def _strip_quoted_email_reply(text: str) -> str:
    """Ignore historical quoted lines starting with '>' when scanning rules.

    We replace quoted lines with spaces of identical length so character offsets in the
    masked copy stay 1-to-1 aligned with the original ``raw_text``.
    """
    pieces: list[str] = []
    for piece in text.splitlines(keepends=True):
        if piece.lstrip().startswith(">") or piece.startswith(("From:", "To:", "Date:")):
            # Keep newline length intact so offsets remain exact.
            newline = piece[len(piece.rstrip("\r\n")) :]
            body = piece[: len(piece) - len(newline)]
            pieces.append((" " * len(body)) + newline)
        else:
            pieces.append(piece)
    return "".join(pieces)


def _split_skill_list(raw_fragment: str) -> list[str]:
    """Split a comma/and list of skills without breaking parentheticals like (Gemini/OpenAI)."""
    cleaned = raw_fragment.strip().rstrip(".!?;:")
    if not cleaned:
        return []

    parts: list[str] = []
    current: list[str] = []
    depth = 0
    for ch in cleaned:
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        if ch == "," and depth == 0:
            token = "".join(current).strip()
            if token:
                parts.append(token)
            current = []
        else:
            current.append(ch)
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)

    final_skills: list[str] = []
    for part in parts:
        # Handle "Java and Spring Boot, and solid SQL" conservatively.
        if " and solid " in part.lower() and not part.lower().startswith("and solid "):
            sub_parts = re.split(r"\s+and\s+solid\s+", part, flags=re.IGNORECASE)
        elif " and " in part.lower() and "(" not in part and not part.lower().startswith("and "):
            sub_parts = re.split(r"\s+and\s+", part, flags=re.IGNORECASE)
        else:
            sub_parts = [part]
        for sub in sub_parts:
            token = re.sub(
                r"^(?:and\s+)?(?:strong|solid|hands-on\s+with|bonus\s+if)\s+",
                "",
                sub.strip(),
                flags=re.IGNORECASE,
            )
            token = token.strip(" .-")
            if token and token not in final_skills:
                final_skills.append(token)
    return final_skills


def _extract_role_and_partner(
    raw_text: str,
    doc_type: RequirementDocType,
) -> tuple[str, str | None]:
    """Extract role title and partner name across JD, email, Slack, and transcript formats."""
    role = "Unspecified Role"
    partner: str | None = None

    # Markdown JD heading: "# Role - PARTNER (desc)"
    md_heading = re.search(r"^#\s+([^\n#]+)", raw_text, re.MULTILINE)
    if md_heading:
        heading_text = md_heading.group(1).strip()
        if " - " in heading_text:
            role_part, rest = heading_text.split(" - ", 1)
            role = role_part.strip()
            partner = rest.split("(", 1)[0].strip()
        else:
            role = heading_text

    # Email subject: "Subject: New requirement - Role"
    subj_match = re.search(r"^Subject:\s*(?:New requirement\s*-\s*)?([^\n]+)", raw_text, re.MULTILINE | re.IGNORECASE)
    if subj_match:
        role = subj_match.group(1).strip()
    partner_sig = re.search(r"Hiring team,\s*([A-Z][A-Za-z0-9 &]+)", raw_text)
    if partner_sig:
        partner = partner_sig.group(1).split("(", 1)[0].strip()

    # Slack export channel & "we need a <role> for ..."
    if doc_type == "slack" or re.search(r"#partner-", raw_text):
        chan = re.search(r"#(partner-[a-z0-9-]+)", raw_text, re.IGNORECASE)
        if chan:
            partner = chan.group(1).replace("partner-", "").upper()
        need = re.search(r"we need (?:an?|the)\s+([^\n.]+?)(?:\s+for\b|\.|$)", raw_text, re.IGNORECASE)
        if need:
            role = need.group(1).strip().title()

    # Call transcript explicit lines
    role_line = re.search(r"^Role:\s*([^\n]+)", raw_text, re.MULTILINE | re.IGNORECASE)
    if role_line:
        role = role_line.group(1).strip()
    partner_line = re.search(r"^Partner:\s*([^\n(]+)", raw_text, re.MULTILINE | re.IGNORECASE)
    if partner_line:
        partner = partner_line.group(1).strip()

    return role, partner


def _extract_skills(
    raw_text: str,
    masked_text: str,
    source_doc_id: str,
) -> tuple[list[str], list[str], list[RequirementClause]]:
    """Extract must-have and nice-to-have skill lists with exact source clauses."""
    must_have: list[str] = []
    nice_to_have: list[str] = []
    clauses: list[RequirementClause] = []

    def _add_unique(target: list[str], items: list[str]) -> None:
        for item in items:
            if item.lower() not in {existing.lower() for existing in target}:
                target.append(item)

    # 1. Markdown JD bullet sections ("## Must have" / "## Nice to have")
    current_sec: str | None = None
    cursor = 0
    for piece in masked_text.splitlines(keepends=True):
        content = piece.rstrip("\r\n")
        stripped = content.strip()
        if stripped.startswith("## "):
            heading = stripped[3:].strip().lower()
            if "must have" in heading:
                current_sec = "must"
            elif "nice to have" in heading:
                current_sec = "nice"
            else:
                current_sec = None
        elif current_sec and stripped.startswith("- "):
            skill = stripped[2:].strip()
            if skill:
                if current_sec == "must":
                    _add_unique(must_have, [skill])
                    clauses.append(
                        _make_clause("must_have_skills", raw_text, cursor, cursor + len(content), source_doc_id)
                    )
                else:
                    _add_unique(nice_to_have, [skill])
                    clauses.append(
                        _make_clause("nice_to_have_skills", raw_text, cursor, cursor + len(content), source_doc_id)
                    )
        cursor += len(piece)

    # 2. Email style: "hands-on with X, Y, Z. If they also know A, B, even better."
    hands_on = re.search(r"hands-on\s+with\s+([^.\n]+)", masked_text, re.IGNORECASE)
    if hands_on:
        _add_unique(must_have, _split_skill_list(hands_on.group(1)))
        clauses.append(_make_clause("must_have_skills", raw_text, hands_on.start(0), hands_on.end(0), source_doc_id))

    also_know = re.search(r"if\s+they\s+also\s+know\s+([^.\n]+?)(?:,\s*even\s+better|\.|$)", masked_text, re.IGNORECASE)
    if also_know:
        _add_unique(nice_to_have, _split_skill_list(also_know.group(1)))
        clauses.append(_make_clause("nice_to_have_skills", raw_text, also_know.start(0), also_know.end(0), source_doc_id))

    # 3. Slack style: "core stuff: X, Y" / "bonus if A, B"
    core = re.search(r"core\s+stuff\s*:\s*([^\n]+)", masked_text, re.IGNORECASE)
    if core:
        _add_unique(must_have, _split_skill_list(core.group(1)))
        clauses.append(_make_clause("must_have_skills", raw_text, core.start(0), core.end(0), source_doc_id))

    bonus = re.search(r"bonus\s+if\s+([^\n]+)", masked_text, re.IGNORECASE)
    if bonus:
        _add_unique(nice_to_have, _split_skill_list(bonus.group(1)))
        clauses.append(_make_clause("nice_to_have_skills", raw_text, bonus.start(0), bonus.end(0), source_doc_id))

    # 4. Call transcript style: "Partner: Strong X and Y, and solid Z. A and B would help."
    strong = re.search(r"Partner:\s*Strong\s+([^.\n]+)", masked_text, re.IGNORECASE)
    if strong:
        _add_unique(must_have, _split_skill_list(strong.group(1)))
        clauses.append(_make_clause("must_have_skills", raw_text, strong.start(0), strong.end(0), source_doc_id))

    would_help = re.search(r"([A-Za-z0-9+.#/,()\s-]+?)\s+would\s+help", masked_text, re.IGNORECASE)
    if would_help:
        _add_unique(nice_to_have, _split_skill_list(would_help.group(1)))
        clauses.append(_make_clause("nice_to_have_skills", raw_text, would_help.start(0), would_help.end(0), source_doc_id))

    # 5. Inline generic labels: "Must have: ..." / "Nice to have: ..." / "Required: ..."
    inline_must = re.search(r"(?:must[\s-]have|required(?:\s+skills)?)\s*:\s*([^\n.]+)", masked_text, re.IGNORECASE)
    if inline_must and not must_have:
        _add_unique(must_have, _split_skill_list(inline_must.group(1)))
        clauses.append(_make_clause("must_have_skills", raw_text, inline_must.start(0), inline_must.end(0), source_doc_id))

    inline_nice = re.search(r"(?:nice[\s-]to[\s-]have|preferred(?:\s+skills)?)\s*:\s*([^\n.]+)", masked_text, re.IGNORECASE)
    if inline_nice and not nice_to_have:
        _add_unique(nice_to_have, _split_skill_list(inline_nice.group(1)))
        clauses.append(_make_clause("nice_to_have_skills", raw_text, inline_nice.start(0), inline_nice.end(0), source_doc_id))

    return must_have, nice_to_have, clauses


def _extract_batches(
    raw_text: str,
    masked_text: str,
    source_doc_id: str,
) -> tuple[list[int], list[RequirementClause]]:
    """Extract eligible graduation batch years without grabbing email or joining dates.

    Inline requirements often place ``Batch 2028.`` and ``Start 2027-01-11.`` on the same
    line. Masking full calendar dates before scanning years prevents joining-date years
    from leaking into ``eligible_batches``.
    """
    years: set[int] = set()
    clauses: list[RequirementClause] = []

    for match in BATCH_CONTEXT_RE.finditer(masked_text):
        line_text = match.group(0)
        # Skip Slack/transcript question lines like "got it. batch and cgpa?"
        if line_text.strip().endswith("?") and not BATCH_YEAR_RE.search(line_text):
            continue
        date_scrubbed = ISO_DATE_RE.sub("DATE", line_text)
        date_scrubbed = DAY_MONTH_YEAR_RE.sub("DATE", date_scrubbed)
        found = [int(y) for y in BATCH_YEAR_RE.findall(date_scrubbed)]
        if found:
            years.update(found)
            clauses.append(
                _make_clause("eligible_batches", raw_text, match.start(0), match.end(0), source_doc_id)
            )

    # Fallback for terse Slack replies like "2028, cgpa 8.0+"
    if not years:
        for match in re.finditer(r":\s*(202[4-9]|203[0-5])\s*,\s*cgpa", masked_text, re.IGNORECASE):
            years.add(int(match.group(1)))
            clauses.append(
                _make_clause("eligible_batches", raw_text, match.start(1), match.end(1), source_doc_id)
            )

    return sorted(years), clauses


def _extract_cgpa_policy(
    raw_text: str,
    masked_text: str,
    source_doc_id: str,
) -> tuple[float | None, str, list[RequirementClause], list[RequirementContradiction]]:
    """Extract CGPA cutoff policy and flag conflicts such as REQ-04."""
    clauses: list[RequirementClause] = []
    contradictions: list[RequirementContradiction] = []

    cutoff_values: list[tuple[float, RequirementClause]] = []
    for match in CGPA_CUTOFF_RE.finditer(masked_text):
        val = float(match.group(1))
        clause = _make_clause("min_cgpa", raw_text, match.start(0), match.end(0), source_doc_id)
        cutoff_values.append((val, clause))
        clauses.append(clause)

    no_filter_clauses: list[RequirementClause] = []
    for match in CGPA_NO_FILTER_RE.finditer(masked_text):
        clause = _make_clause("min_cgpa", raw_text, match.start(0), match.end(0), source_doc_id)
        no_filter_clauses.append(clause)
        clauses.append(clause)

    distinct_cutoffs = sorted({round(v, 4) for v, _ in cutoff_values})
    if cutoff_values and no_filter_clauses:
        contradictions.append(
            RequirementContradiction(
                field_name="min_cgpa",
                description=(
                    f"Requirement specifies a numeric CGPA cutoff ({distinct_cutoffs[0]}) "
                    "but also states that grades are not filtered."
                ),
                clauses=[cutoff_values[0][1], no_filter_clauses[0]],
            )
        )
        return None, "contradicted", clauses, contradictions

    if len(distinct_cutoffs) > 1:
        first_by_val = {round(v, 4): c for v, c in cutoff_values}
        contradictions.append(
            RequirementContradiction(
                field_name="min_cgpa",
                description=(
                    f"Requirement contains conflicting CGPA cutoffs: {distinct_cutoffs}."
                ),
                clauses=[first_by_val[v] for v in distinct_cutoffs],
            )
        )
        return None, "contradicted", clauses, contradictions

    if distinct_cutoffs:
        return distinct_cutoffs[0], "minimum", clauses, contradictions

    if no_filter_clauses:
        return None, "no_filter", clauses, contradictions

    return None, "missing", clauses, contradictions


def _extract_work_arrangement(
    raw_text: str,
    masked_text: str,
    source_doc_id: str,
) -> tuple[str, str | None, list[RequirementClause], list[RequirementContradiction]]:
    """Extract remote/onsite/hybrid policy and flag contradictions such as REQ-06."""
    clauses: list[RequirementClause] = []
    contradictions: list[RequirementContradiction] = []

    remote_clauses: list[RequirementClause] = []
    for match in REMOTE_CLAUSE_RE.finditer(masked_text):
        clause = _make_clause("work_arrangement", raw_text, match.start(0), match.end(0), source_doc_id)
        remote_clauses.append(clause)
        clauses.append(clause)

    onsite_matches: list[tuple[str, RequirementClause]] = []
    for match in ONSITE_CITY_RE.finditer(masked_text):
        raw_city = match.group(1).strip()
        if raw_city.lower() in _NON_CITY_FOLLOWERS:
            continue
        city = raw_city.title()
        clause = _make_clause("work_location", raw_text, match.start(0), match.end(0), source_doc_id)
        onsite_matches.append((city, clause))
        clauses.append(clause)

    hybrid_matches: list[tuple[str, RequirementClause]] = []
    for match in HYBRID_CITY_RE.finditer(masked_text):
        city = match.group(1).strip().title()
        clause = _make_clause("work_location", raw_text, match.start(0), match.end(0), source_doc_id)
        hybrid_matches.append((city, clause))
        clauses.append(clause)

    if remote_clauses and (onsite_matches or hybrid_matches):
        other_clause = onsite_matches[0][1] if onsite_matches else hybrid_matches[0][1]
        other_city = onsite_matches[0][0] if onsite_matches else hybrid_matches[0][0]
        contradictions.append(
            RequirementContradiction(
                field_name="work_arrangement",
                description=(
                    f"Requirement simultaneously mandates on-site/hybrid presence in "
                    f"{other_city} and permits fully remote participation."
                ),
                clauses=[other_clause, remote_clauses[0]],
            )
        )
        return "contradicted", other_city, clauses, contradictions

    distinct_onsite_cities = sorted({city for city, _ in onsite_matches})
    if len(distinct_onsite_cities) > 1:
        first_by_city = {city: cl for city, cl in onsite_matches}
        contradictions.append(
            RequirementContradiction(
                field_name="work_location",
                description=(
                    f"Requirement specifies conflicting on-site locations: "
                    f"{distinct_onsite_cities}."
                ),
                clauses=[first_by_city[c] for c in distinct_onsite_cities],
            )
        )
        return "contradicted", None, clauses, contradictions

    if onsite_matches:
        return "onsite", onsite_matches[0][0], clauses, contradictions
    if hybrid_matches:
        return "hybrid", hybrid_matches[0][0], clauses, contradictions
    if remote_clauses:
        return "remote", None, clauses, contradictions

    # Detect onsite/hybrid declared without a city so the agent asks for the city.
    hybrid_only = HYBRID_ONLY_RE.search(masked_text)
    if hybrid_only:
        clauses.append(_make_clause("work_arrangement", raw_text, hybrid_only.start(0), hybrid_only.end(0), source_doc_id))
        return "hybrid", None, clauses, contradictions
    onsite_only = ONSITE_ONLY_RE.search(masked_text)
    if onsite_only:
        clauses.append(_make_clause("work_arrangement", raw_text, onsite_only.start(0), onsite_only.end(0), source_doc_id))
        return "onsite", None, clauses, contradictions

    return "missing", None, clauses, contradictions


def _infer_cohort_year(raw_text: str) -> int:
    header_year = EMAIL_HEADER_DATE_RE.search(raw_text)
    if header_year:
        year = int(header_year.group(1))
        # Emails sent in December typically recruit for the following January/February cohort.
        if re.search(r"^Date:\s*.*?\b(?:nov|dec)\b", raw_text, re.MULTILINE | re.IGNORECASE):
            return year + 1
        return year
    return DEFAULT_COHORT_YEAR


def _extract_start_date(
    raw_text: str,
    masked_text: str,
    source_doc_id: str,
) -> tuple[date | None, list[RequirementClause], list[RequirementContradiction]]:
    """Parse explicit or month/day joining date constraints without inventing missing dates."""
    clauses: list[RequirementClause] = []
    contradictions: list[RequirementContradiction] = []
    default_year = _infer_cohort_year(raw_text)
    found_dates: list[tuple[date, RequirementClause]] = []

    def _scan_text(text: str, offset: int) -> None:
        # 1. ISO date YYYY-MM-DD
        for m in ISO_DATE_RE.finditer(text):
            try:
                parsed = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                clause = _make_clause("start_date", raw_text, offset + m.start(0), offset + m.end(0), source_doc_id)
                found_dates.append((parsed, clause))
                return
            except ValueError:
                continue

        # 2. Day Month Year (e.g. "11 January 2027")
        for m in DAY_MONTH_YEAR_RE.finditer(text):
            try:
                month = MONTH_NAME_MAP[m.group(2).lower()]
                parsed = date(int(m.group(3)), month, int(m.group(1)))
                clause = _make_clause("start_date", raw_text, offset + m.start(0), offset + m.end(0), source_doc_id)
                found_dates.append((parsed, clause))
                return
            except ValueError:
                continue

        # 3. Ordinal phrase (e.g. "First of February")
        for m in ORDINAL_MONTH_RE.finditer(text):
            try:
                day = ORDINAL_WORDS[m.group(1).lower()]
                month = MONTH_NAME_MAP[m.group(2).lower()]
                parsed = date(default_year, month, day)
                clause = _make_clause("start_date", raw_text, offset + m.start(0), offset + m.end(0), source_doc_id)
                found_dates.append((parsed, clause))
                return
            except ValueError:
                continue

        # 4. Day Month without year (e.g. "18 January", "18 Jan")
        for m in DAY_MONTH_RE.finditer(text):
            try:
                month = MONTH_NAME_MAP[m.group(2).lower()]
                parsed = date(default_year, month, int(m.group(1)))
                clause = _make_clause("start_date", raw_text, offset + m.start(0), offset + m.end(0), source_doc_id)
                found_dates.append((parsed, clause))
                return
            except ValueError:
                continue

    for line_match in START_LINE_RE.finditer(masked_text):
        _scan_text(line_match.group(0), line_match.start(0))

    # Call transcripts put "Start date?" on one line and "Partner: First of February." on the next.
    if not found_dates:
        lines = masked_text.splitlines(keepends=True)
        offsets: list[int] = []
        cursor = 0
        for piece in lines:
            offsets.append(cursor)
            cursor += len(piece)
        for idx, piece in enumerate(lines):
            if "start date" in piece.lower() and idx + 1 < len(lines):
                _scan_text(lines[idx + 1], offsets[idx + 1])

    for _, clause in found_dates:
        clauses.append(clause)

    distinct_dates = sorted({d for d, _ in found_dates})
    if len(distinct_dates) > 1:
        first_by_date = {d: cl for d, cl in found_dates}
        contradictions.append(
            RequirementContradiction(
                field_name="start_date",
                description=(
                    f"Requirement contains conflicting start dates: "
                    f"{[d.isoformat() for d in distinct_dates]}."
                ),
                clauses=[first_by_date[d] for d in distinct_dates],
            )
        )
        return None, clauses, contradictions

    return (distinct_dates[0] if distinct_dates else None), clauses, contradictions


def _extract_other_constraints(masked_text: str) -> list[str]:
    constraints: list[str] = []
    overlap = re.search(r"overlapping\s+\d+\s+hours[^\n.]*", masked_text, re.IGNORECASE)
    if overlap:
        constraints.append(overlap.group(0).strip())
    elif re.search(r"overlap\s+our\s+working\s+day", masked_text, re.IGNORECASE):
        constraints.append("Must overlap partner's working day.")
    duration = re.search(r"\b\d+\s+month\s+capsule\s+internship\b", masked_text, re.IGNORECASE)
    if duration:
        constraints.append(duration.group(0).strip())
    return constraints


def _build_single_clarification(
    contradictions: list[RequirementContradiction],
    missing_fields: list[str],
    work_location: str | None,
) -> tuple[str | None, str | None]:
    """Generate exactly ONE targeted clarifying question for the highest-priority issue."""
    if contradictions:
        first = contradictions[0]
        if first.field_name == "min_cgpa":
            return (
                "min_cgpa",
                "Should we enforce the stated minimum CGPA cutoff or ignore CGPA as mentioned in the recruiter note?",
            )
        if first.field_name == "work_arrangement":
            city_text = f" in {work_location}" if work_location else ""
            return (
                "work_arrangement",
                f"Is this role strictly on-site{city_text} or open to fully remote candidates?",
            )
        if first.field_name == "work_location":
            return (
                "work_location",
                "Which single city should be enforced as the required on-site location for this role?",
            )
        if first.field_name == "start_date":
            return (
                "start_date",
                "Which joining date should we use as the hard availability cutoff?",
            )
        return (
            first.field_name,
            f"Could you clarify the conflicting instructions for {first.field_name} before we build the shortlist?",
        )

    if missing_fields:
        first_missing = missing_fields[0]
        prompts = {
            "eligible_batches": "Which graduation batch(es) are eligible to apply for this role?",
            "min_cgpa": "Is there a minimum CGPA cutoff, or should CGPA not be used as a filter?",
            "work_arrangement": "Is this role remote, hybrid, or on-site (and in which city if not remote)?",
            "work_location": "Which city must candidates be located in for this on-site/hybrid role?",
            "start_date": "What is the required start date / latest acceptable availability date?",
        }
        return first_missing, prompts.get(
            first_missing,
            f"Could you specify the missing {first_missing} requirement before we generate the shortlist?",
        )

    return None, None


def parse_requirement_document(
    *,
    requirement_id: str,
    raw_text: str,
    doc_type: RequirementDocType = "inline",
    source_doc_id: str | None = None,
) -> NormalizedRequirement:
    """Deterministically parse a partner requirement document with exact provenance."""
    doc_id = source_doc_id if source_doc_id is not None else requirement_id
    masked_text = _strip_quoted_email_reply(raw_text)

    role_title, partner_name = _extract_role_and_partner(raw_text, doc_type)
    must_have, nice_to_have, skill_clauses = _extract_skills(raw_text, masked_text, doc_id)
    batches, batch_clauses = _extract_batches(raw_text, masked_text, doc_id)
    min_cgpa, cgpa_policy, cgpa_clauses, cgpa_contradictions = _extract_cgpa_policy(
        raw_text, masked_text, doc_id
    )
    work_arrangement, work_location, work_clauses, work_contradictions = _extract_work_arrangement(
        raw_text, masked_text, doc_id
    )
    start_date, start_clauses, start_contradictions = _extract_start_date(
        raw_text, masked_text, doc_id
    )
    other_constraints = _extract_other_constraints(masked_text)

    all_clauses = [*skill_clauses, *batch_clauses, *cgpa_clauses, *work_clauses, *start_clauses]
    all_contradictions = [*cgpa_contradictions, *work_contradictions, *start_contradictions]

    missing_critical: list[str] = []
    if not batches:
        missing_critical.append("eligible_batches")
    if cgpa_policy == "missing":
        missing_critical.append("min_cgpa")
    if work_arrangement == "missing":
        missing_critical.append("work_arrangement")
    elif work_arrangement in {"onsite", "hybrid"} and not work_location:
        missing_critical.append("work_location")
    if start_date is None and not start_contradictions:
        missing_critical.append("start_date")

    unresolved_rule, clarifying_question = _build_single_clarification(
        all_contradictions, missing_critical, work_location
    )
    needs_clarification = unresolved_rule is not None

    return NormalizedRequirement(
        requirement_id=requirement_id,
        source_doc_id=doc_id,
        doc_type=doc_type,
        partner_name=partner_name,
        role_title=role_title,
        must_have_skills=must_have,
        nice_to_have_skills=nice_to_have,
        eligible_batches=batches,
        min_cgpa=min_cgpa,
        cgpa_policy=cgpa_policy,  # type: ignore[arg-type]
        work_arrangement=work_arrangement,  # type: ignore[arg-type]
        work_location=work_location,
        start_date=start_date,
        other_constraints=other_constraints,
        source_clauses=all_clauses,
        contradictions=all_contradictions,
        missing_critical_fields=missing_critical,
        needs_clarification=needs_clarification,
        clarifying_question=clarifying_question,
        unresolved_rule=unresolved_rule,
        raw_text=raw_text,
        source_sha256=sha256_bytes(raw_text.encode("utf-8")),
    )
