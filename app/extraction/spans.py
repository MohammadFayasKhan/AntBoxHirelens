"""Exact character-offset line indexing, section parsing, and span grounding.

All offsets produced here refer to the unmodified decoded resume text. We never strip,
reformat, or collapse whitespace before indexing, because even one altered newline or
space shifts every downstream ``original_text[start_char:end_char]`` slice.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.ingestion.validators import PROMPT_INJECTION_PATTERNS
from app.models.profiles import EvidenceSpan, EvidenceType

SECTION_HEADER_MAP: dict[str, str] = {
    "education": "education",
    "academic background": "education",
    "skills": "skills",
    "technical skills": "skills",
    "project": "projects",
    "projects": "projects",
    "experience": "experience",
    "work experience": "experience",
    "internship": "experience",
    "internships": "experience",
}

# Truncated headers observed in broken PDF-to-text extractions (first letter clipped).
TRUNCATED_HEADER_RE = re.compile(
    r"^(?:DUCATION|KILLS|ROJECTS?|XPERIENCE|NTERNSHIPS?)$"
)
# Two or more standalone uppercase section words jammed onto one line (column merge).
MERGED_CAPS_HEADER_RE = re.compile(
    r"\b(?:EDUCATION|SKILLS|PROJECTS?|EXPERIENCE|INTERNSHIPS?)\b.*"
    r"\b(?:EDUCATION|SKILLS|PROJECTS?|EXPERIENCE|INTERNSHIPS?)\b"
)
MULTI_SPACE_GAP_RE = re.compile(r"\S\s{3,}\S")
CORE_SECTIONS = ("education", "skills", "projects")


@dataclass(frozen=True)
class IndexedLine:
    """One line of the unmodified resume paired with its exact character offsets."""

    line_id: str
    line_number: int
    start_char: int
    end_char: int
    raw_text: str
    section: str
    is_header_line: bool
    is_injection_line: bool


@dataclass(frozen=True)
class SectionParseResult:
    """Structured line index and structural-health summary for one resume."""

    lines: list[IndexedLine]
    sections_present: set[str]
    has_corrupted_headers: bool
    corruption_reasons: list[str]

    def get_line(self, line_id: str) -> IndexedLine | None:
        """Look up an indexed line by its stable identifier (for example ``L004``)."""
        for line in self.lines:
            if line.line_id == line_id:
                return line
        return None

    def section_range(self, section: str) -> tuple[int, int] | None:
        """Return the ``(start_char, end_char)`` span covering one logical section."""
        matches = [line for line in self.lines if line.section == section and not line.is_header_line]
        if not matches:
            return None
        return matches[0].start_char, matches[-1].end_char


def _line_has_injection(text: str) -> bool:
    return any(pattern.search(text) for pattern in PROMPT_INJECTION_PATTERNS.values())


def _canonical_header(stripped_line: str) -> str | None:
    cleaned = stripped_line.rstrip(":").strip().lower()
    if cleaned in SECTION_HEADER_MAP and len(stripped_line) <= 32:
        return SECTION_HEADER_MAP[cleaned]
    return None


def index_resume_lines(original_text: str) -> SectionParseResult:
    """Split ``original_text`` into exact-offset lines and infer resume sections.

    We track a running character cursor using ``splitlines(keepends=True)`` so line
    endings (``\\n`` or ``\\r\\n``) are accounted for accurately while keeping
    ``raw_text`` free of the trailing newline for cleaner quote matching.
    """
    lines: list[IndexedLine] = []
    sections_present: set[str] = set()
    corruption_reasons: set[str] = set()

    current_section = "header"
    cursor = 0
    in_html_comment = False

    for line_no, piece in enumerate(original_text.splitlines(keepends=True), start=1):
        content = piece.rstrip("\r\n")
        start_char = cursor
        end_char = start_char + len(content)
        cursor += len(piece)

        stripped = content.strip()
        canonical = _canonical_header(stripped) if stripped else None
        is_header = canonical is not None

        if canonical is not None:
            current_section = canonical
            sections_present.add(canonical)
        elif stripped:
            # Check for broken extraction markers without altering the underlying text.
            if TRUNCATED_HEADER_RE.match(stripped):
                corruption_reasons.add("truncated_section_header")
            if MERGED_CAPS_HEADER_RE.search(stripped):
                corruption_reasons.add("merged_section_headers")
            if MULTI_SPACE_GAP_RE.search(content):
                corruption_reasons.add("wide_column_whitespace")

        # Keep multi-line HTML comments flagged as untrusted across every line they span.
        starts_comment = "<!--" in content
        ends_comment = "-->" in content
        is_injection = in_html_comment or starts_comment or _line_has_injection(content)
        if starts_comment and not ends_comment:
            in_html_comment = True
        elif ends_comment:
            in_html_comment = False

        lines.append(
            IndexedLine(
                line_id=f"L{line_no:03d}",
                line_number=line_no,
                start_char=start_char,
                end_char=end_char,
                raw_text=content,
                section=current_section,
                is_header_line=is_header,
                is_injection_line=is_injection,
            )
        )

    # Non-empty resumes missing expected core headings indicate garbled layout or stubs.
    if original_text.strip() and not any(sec in sections_present for sec in CORE_SECTIONS):
        corruption_reasons.add("missing_core_sections")
    elif original_text.strip() and len(sections_present & set(CORE_SECTIONS)) < 2:
        corruption_reasons.add("incomplete_section_structure")

    return SectionParseResult(
        lines=lines,
        sections_present=sections_present,
        has_corrupted_headers=bool(corruption_reasons),
        corruption_reasons=sorted(corruption_reasons),
    )


def _find_all_occurrences(
    haystack: str,
    needle: str,
    offset: int = 0,
    *,
    boundary_only: bool = False,
) -> list[tuple[int, int]]:
    """Return every exact match range for ``needle`` inside ``haystack``.

    When ``boundary_only=True``, matches must sit on non-alphanumeric boundaries so
    standalone tokens like ``SQL`` are not confused with substrings inside
    ``PostgreSQL`` or ``MySQL``.
    """
    if not needle:
        return []
    if boundary_only:
        pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(needle) + r"(?![A-Za-z0-9_])")
        return [(offset + m.start(), offset + m.end()) for m in pattern.finditer(haystack)]
    matches: list[tuple[int, int]] = []
    pos = haystack.find(needle)
    while pos != -1:
        matches.append((offset + pos, offset + pos + len(needle)))
        pos = haystack.find(needle, pos + len(needle))
    return matches


def resolve_quote_span(
    original_text: str,
    quote: str,
    *,
    section: str,
    evidence_type: EvidenceType,
    confidence: float,
    parse_result: SectionParseResult | None = None,
    line_id: str | None = None,
    section_range: tuple[int, int] | None = None,
    occurrence_hint: int | None = None,
) -> EvidenceSpan | None:
    """Resolve a quoted substring to a verified ``EvidenceSpan`` in ``original_text``.

    Resolution deliberately refuses to guess when a quote appears multiple times
    without an anchor:
    1. If ``line_id`` is provided, search only inside that exact line's character range.
    2. Else if ``section_range`` is provided, search only inside that section slice.
    3. Else accept a full-text match only if the quote occurs exactly once.

    For short skill tokens (``skill_listed`` / ``skill_demonstrated``), if raw substring
    matching hits multiple positions because the token appears inside a longer skill name
    (for example ``SQL`` inside ``PostgreSQL``), retry once with non-alphanumeric token
    boundaries. Genuine repeated standalone occurrences are still rejected unless
    ``occurrence_hint`` is provided.
    """
    if not quote:
        return None

    resolved_section = section
    resolved_line_id = line_id

    if line_id is not None and parse_result is not None:
        target = parse_result.get_line(line_id)
        if target is None:
            return None
        slice_text = original_text[target.start_char : target.end_char]
        offset = target.start_char
        resolved_section = target.section
    elif section_range is not None:
        sec_start, sec_end = section_range
        slice_text = original_text[sec_start:sec_end]
        offset = sec_start
    else:
        slice_text = original_text
        offset = 0

    matches = _find_all_occurrences(slice_text, quote, offset=offset)
    if (
        len(matches) > 1
        and occurrence_hint is None
        and evidence_type in {"skill_listed", "skill_demonstrated"}
    ):
        bounded = _find_all_occurrences(slice_text, quote, offset=offset, boundary_only=True)
        if len(bounded) == 1:
            matches = bounded

    if not matches:
        return None

    if len(matches) == 1:
        start_char, end_char = matches[0]
    elif occurrence_hint is not None and 0 <= occurrence_hint < len(matches):
        start_char, end_char = matches[occurrence_hint]
    else:
        # Ambiguous repeated quote with no disambiguating anchor: reject safely.
        return None

    if original_text[start_char:end_char] != quote:
        return None

    return EvidenceSpan(
        quote=quote,
        start_char=start_char,
        end_char=end_char,
        section=resolved_section,
        evidence_type=evidence_type,
        confidence=confidence,
        line_id=resolved_line_id,
    )


def find_all_exact_spans(
    original_text: str,
    pattern: re.Pattern[str],
    *,
    parse_result: SectionParseResult,
    evidence_type: EvidenceType,
    confidence: float,
    sections: set[str] | None = None,
    skip_injection_lines: bool = True,
    group: int = 0,
) -> list[EvidenceSpan]:
    """Run a regex deterministically line-by-line and return verified ``EvidenceSpan``s."""
    spans: list[EvidenceSpan] = []
    for line in parse_result.lines:
        if sections is not None and line.section not in sections:
            continue
        if skip_injection_lines and line.is_injection_line:
            continue
        for match in pattern.finditer(line.raw_text):
            quote = match.group(group)
            if not quote:
                continue
            start_char = line.start_char + match.start(group)
            end_char = line.start_char + match.end(group)
            if original_text[start_char:end_char] != quote:
                continue
            spans.append(
                EvidenceSpan(
                    quote=quote,
                    start_char=start_char,
                    end_char=end_char,
                    section=line.section,
                    evidence_type=evidence_type,
                    confidence=confidence,
                    line_id=line.line_id,
                )
            )
    return spans
