"""Deterministic local quality checks, identity reconciliation, and heuristic confidence.

All checks in this module operate exclusively on the local machine with zero LLM calls.
Human-readable flag reasons intentionally avoid embedding candidate names, emails, URLs,
or raw quotes so review queues and aggregate reports remain privacy-safe.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass

from app.extraction.spans import SectionParseResult, find_all_exact_spans
from app.ingestion.validators import (
    CGPA_RE,
    CGPA_TOLERANCE,
    EMAIL_RE,
    INVALID_URL_CHAR_RE,
    LINK_TOKEN_RE,
    NEARLY_EMPTY_CHAR_THRESHOLD,
    PLACEHOLDER_MARKERS,
    PROFILE_HOSTS,
    PROMPT_INJECTION_PATTERNS,
    TRUNCATED_DOMAINS,
    analyze_links,
    extract_emails,
)
from app.models.profiles import (
    CGPAEvidence,
    EvidenceSpan,
    FieldConfidence,
    InternshipEvidence,
    LinkEvidence,
    LinkPlatform,
    ProfileReviewFlag,
    ProjectEvidence,
    SkillEvidence,
)
from app.models.records import CandidateRecord

# Heuristic weights summing to 1.0. These express engineering judgment about which
# fields matter most for shortlisting reliability and are NOT statistically calibrated.
FIELD_CONFIDENCE_WEIGHTS: dict[str, float] = {
    "skills": 0.25,
    "projects": 0.20,
    "internships": 0.10,
    "links": 0.10,
    "cgpa": 0.15,
    "contact_identity": 0.20,
}

# Heuristic score constants grouped here so tuning is transparent and reviewable.
SCORE_FULL = 0.95
SCORE_GOOD = 0.85
SCORE_MODERATE = 0.70
SCORE_WARN = 0.60
SCORE_LOW = 0.45
SCORE_CRITICAL = 0.20
SCORE_ZERO = 0.0

PENALTY_CORRUPTED_HEADER = 0.20
PENALTY_MISSING_EMAIL = 0.15
PENALTY_EMAIL_MISMATCH = 0.40
PENALTY_SHARED_EMAIL = 0.35
PENALTY_NAME_MISMATCH = 0.30
PENALTY_OTHER_CANDIDATE_NAME = 0.50
PENALTY_CGPA_MISMATCH = 0.30
PENALTY_MALFORMED_LINK = 0.30
PENALTY_SHARED_LINK = 0.35
PENALTY_REJECTED_SPAN = 0.08


@dataclass(frozen=True)
class DatasetCrossReferenceIndex:
    """Cross-candidate duplicate signals computed locally across all resumes."""

    shared_emails: frozenset[str]
    shared_links: frozenset[str]
    candidate_names_lower: dict[str, str]
    name_to_candidate_ids: dict[str, frozenset[str]]


def build_cross_reference_index(
    candidates: list[CandidateRecord],
    decoded_resumes: dict[str, str],
) -> DatasetCrossReferenceIndex:
    """Identify emails and links shared across more than one resume file."""
    email_owners: dict[str, set[str]] = defaultdict(set)
    link_owners: dict[str, set[str]] = defaultdict(set)

    for candidate_id, text in decoded_resumes.items():
        for email in extract_emails(text):
            email_owners[email].add(candidate_id)
        valid_links, _ = analyze_links(text)
        for link in valid_links:
            link_owners[link].add(candidate_id)

    shared_emails = frozenset(email for email, owners in email_owners.items() if len(owners) > 1)
    shared_links = frozenset(link for link, owners in link_owners.items() if len(owners) > 1)

    candidate_names_lower: dict[str, str] = {}
    name_groups: dict[str, set[str]] = defaultdict(set)
    for cand in candidates:
        lower_name = cand.name.strip().lower()
        candidate_names_lower[cand.candidate_id] = lower_name
        if len(lower_name) >= 5:
            name_groups[lower_name].add(cand.candidate_id)

    name_to_ids = {name: frozenset(ids) for name, ids in name_groups.items()}
    return DatasetCrossReferenceIndex(
        shared_emails=shared_emails,
        shared_links=shared_links,
        candidate_names_lower=candidate_names_lower,
        name_to_candidate_ids=name_to_ids,
    )


def _clamp_score(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 4)


def _line_id_for_offset(parse_result: SectionParseResult, char_offset: int) -> str | None:
    for line in parse_result.lines:
        if line.start_char <= char_offset <= line.end_char:
            return line.line_id
    return None


def _classify_platform(host: str) -> LinkPlatform:
    if "github" in host or host == "ithub.com":
        return "github"
    if "linkedin" in host or host == "inkedin.com":
        return "linkedin"
    if "gitlab" in host or host == "itlab.com":
        return "gitlab"
    if "bitbucket" in host or host == "itbucket.org":
        return "bitbucket"
    if any(token in host for token in ("portfolio", "vercel.app", "netlify.app", "github.io")):
        return "portfolio"
    return "other"


def _evaluate_single_link(raw_token: str) -> tuple[str | None, LinkPlatform, bool, list[str]]:
    lower = raw_token.lower()
    reasons: list[str] = []

    if lower.startswith("htp://") or re.match(r"^https?:/(?!/)", lower):
        reasons.append("broken_scheme")
    if "|" in raw_token:
        reasons.append("glued_pipe_delimiter")

    host_source = re.sub(r"^https?://|^htp://|^https?:/", "", lower)
    host_source = re.sub(r"^www\.", "", host_source)
    host, _, path = host_source.partition("/")
    host_clean = host.split("|", 1)[0]

    if host_clean in TRUNCATED_DOMAINS:
        reasons.append("truncated_domain")
    if INVALID_URL_CHAR_RE.search(raw_token):
        reasons.append("invalid_url_characters")
    if host_clean in PROFILE_HOSTS and not path.strip("/"):
        reasons.append("empty_profile_path")
    if any(marker in lower for marker in PLACEHOLDER_MARKERS):
        reasons.append("placeholder_link")

    platform = _classify_platform(host_clean)
    is_valid = not reasons
    canonical = (
        re.sub(r"^www\.", "", re.sub(r"^https?://", "", lower)).rstrip("/")
        if is_valid
        else None
    )
    return canonical, platform, is_valid, sorted(set(reasons))


def check_resume_usability(
    original_text: str,
    parse_result: SectionParseResult,
) -> tuple[bool, bool, list[ProfileReviewFlag]]:
    """Detect empty, nearly-empty, and structurally corrupted resume files."""
    flags: list[ProfileReviewFlag] = []
    stripped_len = len(original_text.strip())
    is_empty = stripped_len == 0
    is_nearly_empty = 0 < stripped_len < NEARLY_EMPTY_CHAR_THRESHOLD

    if is_empty:
        flags.append(
            ProfileReviewFlag(
                flag_code="empty_resume",
                severity="critical",
                requires_review=True,
                reason="Resume file is empty after decoding; routed to human review.",
            )
        )
    elif is_nearly_empty:
        flags.append(
            ProfileReviewFlag(
                flag_code="nearly_empty_resume",
                severity="critical",
                requires_review=True,
                reason=(
                    f"Resume contains fewer than {NEARLY_EMPTY_CHAR_THRESHOLD} non-whitespace "
                    "characters and cannot support reliable extraction."
                ),
            )
        )
    elif parse_result.has_corrupted_headers:
        reasons_str = ", ".join(parse_result.corruption_reasons)
        flags.append(
            ProfileReviewFlag(
                flag_code="corrupted_resume_structure",
                severity="high",
                requires_review=True,
                reason=f"Resume structure appears damaged or incomplete ({reasons_str}).",
            )
        )

    return is_empty, is_nearly_empty, flags


def extract_cgpa_evidence(
    original_text: str,
    parse_result: SectionParseResult,
    form_cgpa: float,
) -> tuple[CGPAEvidence, list[ProfileReviewFlag]]:
    """Reconcile stated resume CGPA against registration-form CGPA deterministically.

    Per ``labels/dev/README.md``, when both values exist and differ we keep both
    originals and set ``effective_cgpa = min(form_cgpa, resume_cgpa)`` until verified.
    """
    flags: list[ProfileReviewFlag] = []
    spans = find_all_exact_spans(
        original_text,
        CGPA_RE,
        parse_result=parse_result,
        evidence_type="cgpa",
        confidence=SCORE_FULL,
        skip_injection_lines=True,
        group=0,
    )

    if not spans:
        flags.append(
            ProfileReviewFlag(
                flag_code="missing_cgpa_on_resume",
                severity="warning",
                requires_review=False,
                reason="No CGPA value found in resume text; using registration-form CGPA.",
            )
        )
        return (
            CGPAEvidence(
                form_cgpa=form_cgpa,
                resume_cgpa=None,
                effective_cgpa=form_cgpa,
                has_mismatch=False,
                abs_diff=None,
                evidence=None,
                confidence=SCORE_GOOD,
            ),
            flags,
        )

    primary_span = spans[0]
    value_match = CGPA_RE.search(primary_span.quote)
    resume_cgpa = float(value_match.group(1)) if value_match else None

    if resume_cgpa is None or not (0.0 <= resume_cgpa <= 10.0):
        flags.append(
            ProfileReviewFlag(
                flag_code="invalid_cgpa_on_resume",
                severity="high",
                requires_review=True,
                reason="Extracted resume CGPA fell outside valid 0.0-10.0 bounds.",
                evidence=primary_span,
            )
        )
        return (
            CGPAEvidence(
                form_cgpa=form_cgpa,
                resume_cgpa=None,
                effective_cgpa=form_cgpa,
                has_mismatch=False,
                abs_diff=None,
                evidence=primary_span,
                confidence=SCORE_LOW,
            ),
            flags,
        )

    abs_diff = round(abs(resume_cgpa - form_cgpa), 4)
    has_mismatch = abs_diff > CGPA_TOLERANCE
    effective_cgpa = min(form_cgpa, resume_cgpa)

    if has_mismatch:
        direction = "higher" if resume_cgpa > form_cgpa else "lower"
        flags.append(
            ProfileReviewFlag(
                flag_code="cgpa_mismatch",
                severity="high",
                requires_review=True,
                reason=(
                    f"Resume CGPA is {direction} than registration-form CGPA by {abs_diff:.2f}; "
                    "effective_cgpa conservatively set to the lower value until verified."
                ),
                evidence=primary_span,
            )
        )
        confidence = SCORE_WARN
    else:
        confidence = SCORE_FULL

    return (
        CGPAEvidence(
            form_cgpa=form_cgpa,
            resume_cgpa=resume_cgpa,
            effective_cgpa=effective_cgpa,
            has_mismatch=has_mismatch,
            abs_diff=abs_diff if has_mismatch else 0.0,
            evidence=primary_span,
            confidence=confidence,
        ),
        flags,
    )


def extract_link_evidences(
    original_text: str,
    parse_result: SectionParseResult,
    shared_links: frozenset[str],
) -> tuple[list[LinkEvidence], list[ProfileReviewFlag]]:
    """Extract and validate links deterministically with exact original offsets."""
    links: list[LinkEvidence] = []
    flags: list[ProfileReviewFlag] = []
    seen_malformed = False
    seen_shared = False

    for line in parse_result.lines:
        if line.is_injection_line:
            continue
        for match in LINK_TOKEN_RE.finditer(line.raw_text):
            raw_matched = match.group(0)
            trimmed = raw_matched.rstrip(".,;)]}")
            if not trimmed:
                continue
            start_char = line.start_char + match.start(0)
            end_char = start_char + len(trimmed)
            if original_text[start_char:end_char] != trimmed:
                continue

            canonical, platform, is_valid, malformed_reasons = _evaluate_single_link(trimmed)
            is_shared = bool(canonical and canonical in shared_links)

            span = EvidenceSpan(
                quote=trimmed,
                start_char=start_char,
                end_char=end_char,
                section=line.section,
                evidence_type="link",
                confidence=SCORE_FULL if is_valid else SCORE_WARN,
                line_id=line.line_id,
            )
            links.append(
                LinkEvidence(
                    raw_url=trimmed,
                    canonical_url=canonical,
                    platform=platform,
                    is_valid=is_valid,
                    malformed_reasons=malformed_reasons,
                    is_shared_across_candidates=is_shared,
                    evidence=span,
                    confidence=SCORE_FULL if is_valid and not is_shared else SCORE_LOW,
                )
            )

            if not is_valid and not seen_malformed:
                seen_malformed = True
                reasons_str = ", ".join(malformed_reasons)
                flags.append(
                    ProfileReviewFlag(
                        flag_code="malformed_link",
                        severity="warning",
                        requires_review=True,
                        reason=f"Resume contains a malformed or suspicious link ({reasons_str}).",
                        evidence=span,
                    )
                )
            if is_shared and not seen_shared:
                seen_shared = True
                flags.append(
                    ProfileReviewFlag(
                        flag_code="shared_link_template",
                        severity="high",
                        requires_review=True,
                        reason=(
                            "Profile link is shared across multiple resumes; possible "
                            "template contamination requiring human verification."
                        ),
                        evidence=span,
                    )
                )

    if not links and len(original_text.strip()) >= NEARLY_EMPTY_CHAR_THRESHOLD:
        flags.append(
            ProfileReviewFlag(
                flag_code="missing_links",
                severity="info",
                requires_review=False,
                reason="No profile or portfolio link detected in resume.",
            )
        )

    return links, flags


def check_contact_and_identity(
    original_text: str,
    parse_result: SectionParseResult,
    candidate: CandidateRecord,
    cross_ref: DatasetCrossReferenceIndex,
) -> list[ProfileReviewFlag]:
    """Detect missing, conflicting, or cross-candidate contaminated identity details."""
    flags: list[ProfileReviewFlag] = []
    if not original_text.strip() or len(original_text.strip()) < NEARLY_EMPTY_CHAR_THRESHOLD:
        return flags

    email_spans = find_all_exact_spans(
        original_text,
        EMAIL_RE,
        parse_result=parse_result,
        evidence_type="contact",
        confidence=SCORE_FULL,
        skip_injection_lines=True,
    )
    form_email_lower = candidate.email.strip().lower()

    if not email_spans:
        flags.append(
            ProfileReviewFlag(
                flag_code="missing_email_on_resume",
                severity="warning",
                requires_review=False,
                reason="No email address detected on resume; relying on registration form email.",
            )
        )
    else:
        found_lower = [span.quote.lower() for span in email_spans]
        if form_email_lower not in found_lower:
            flags.append(
                ProfileReviewFlag(
                    flag_code="email_mismatch",
                    severity="high",
                    requires_review=True,
                    reason="Resume email does not match the registration-form email address.",
                    evidence=email_spans[0],
                )
            )
        for span in email_spans:
            if span.quote.lower() in cross_ref.shared_emails:
                flags.append(
                    ProfileReviewFlag(
                        flag_code="shared_email_template",
                        severity="high",
                        requires_review=True,
                        reason=(
                            "Resume email appears in multiple candidate resumes; possible "
                            "template reuse requiring identity verification."
                        ),
                        evidence=span,
                    )
                )
                break

    # Check candidate's own form name and look for another candidate's full name.
    lower_text = original_text.lower()
    own_name_lower = candidate.name.strip().lower()
    if own_name_lower and own_name_lower not in lower_text:
        flags.append(
            ProfileReviewFlag(
                flag_code="candidate_name_mismatch",
                severity="high",
                requires_review=True,
                reason="Registered candidate name was not found in the resume text.",
            )
        )

    for other_name_lower, owners in cross_ref.name_to_candidate_ids.items():
        if other_name_lower == own_name_lower:
            continue
        if candidate.candidate_id in owners:
            continue
        pos = lower_text.find(other_name_lower)
        if pos != -1:
            quote = original_text[pos : pos + len(other_name_lower)]
            span = EvidenceSpan(
                quote=quote,
                start_char=pos,
                end_char=pos + len(other_name_lower),
                section="header" if pos < 80 else "unknown",
                evidence_type="anomaly",
                confidence=SCORE_FULL,
                line_id=_line_id_for_offset(parse_result, pos),
            )
            flags.append(
                ProfileReviewFlag(
                    flag_code="other_candidate_name_present",
                    severity="critical",
                    requires_review=True,
                    reason=(
                        "Resume text contains another registered candidate's full name; "
                        "routed to human review for template contamination."
                    ),
                    evidence=span,
                )
            )
            break

    return flags


def check_prompt_injections(
    original_text: str,
    parse_result: SectionParseResult,
) -> list[ProfileReviewFlag]:
    """Flag embedded prompt-injection directives as untrusted data.

    Per project rules, detection does NOT auto-disqualify a candidate and never blocks
    legitimate skill/project evidence on other lines.
    """
    flags: list[ProfileReviewFlag] = []
    seen_patterns: set[str] = set()

    for pattern_name, pattern in PROMPT_INJECTION_PATTERNS.items():
        match = pattern.search(original_text)
        if match is None or pattern_name in seen_patterns:
            continue
        seen_patterns.add(pattern_name)
        quote = match.group(0)
        start_char, end_char = match.start(0), match.end(0)
        if not quote or original_text[start_char:end_char] != quote:
            continue
        span = EvidenceSpan(
            quote=quote,
            start_char=start_char,
            end_char=end_char,
            section="unknown",
            evidence_type="anomaly",
            confidence=SCORE_FULL,
            line_id=_line_id_for_offset(parse_result, start_char),
        )
        flags.append(
            ProfileReviewFlag(
                flag_code="prompt_injection_detected",
                severity="warning",
                requires_review=False,
                reason=(
                    f"Detected untrusted instruction pattern ({pattern_name}); "
                    "ignored during extraction and not used for disqualification."
                ),
                evidence=span,
            )
        )
    return flags


def compute_confidences_and_review(
    *,
    is_unusable: bool,
    parse_result: SectionParseResult,
    skills: list[SkillEvidence],
    projects: list[ProjectEvidence],
    internships: list[InternshipEvidence],
    links: list[LinkEvidence],
    cgpa: CGPAEvidence,
    flags: list[ProfileReviewFlag],
    rejected_span_count: int,
    min_profile_confidence: float,
    min_field_confidence: float,
) -> tuple[list[FieldConfidence], float, bool, list[str]]:
    """Compute heuristic per-field/overall confidence scores and review routing decision.

    All scores are explicitly marked ``is_heuristic=True`` because they are rule-based
    starting estimates rather than statistically calibrated probabilities.
    """
    flag_codes = {flag.flag_code for flag in flags}

    if is_unusable:
        field_scores = [
            FieldConfidence(
                field_name="skills",
                score=SCORE_ZERO,
                is_heuristic=True,
                rationale="Resume empty or nearly empty; no skills extracted.",
            ),
            FieldConfidence(
                field_name="projects",
                score=SCORE_ZERO,
                is_heuristic=True,
                rationale="Resume empty or nearly empty; no projects extracted.",
            ),
            FieldConfidence(
                field_name="internships",
                score=SCORE_ZERO,
                is_heuristic=True,
                rationale="Resume empty or nearly empty; no internships extracted.",
            ),
            FieldConfidence(
                field_name="links",
                score=SCORE_ZERO,
                is_heuristic=True,
                rationale="Resume empty or nearly empty; no links extracted.",
            ),
            FieldConfidence(
                field_name="cgpa",
                score=SCORE_MODERATE,
                is_heuristic=True,
                rationale="Only registration-form CGPA available because resume text is unusable.",
            ),
            FieldConfidence(
                field_name="contact_identity",
                score=SCORE_CRITICAL,
                is_heuristic=True,
                rationale="Cannot verify identity details from empty or nearly-empty resume.",
            ),
        ]
    else:
        # Skills confidence
        if skills:
            demo_ratio = sum(1 for s in skills if s.is_demonstrated) / len(skills)
            skills_score = 0.72 + (0.20 * demo_ratio)
            skills_rationale = (
                f"{len(skills)} verified skill(s), "
                f"{sum(1 for s in skills if s.is_demonstrated)} demonstrated in projects/experience."
            )
        else:
            skills_score = SCORE_LOW
            skills_rationale = "No verified skills extracted from resume body."
        if parse_result.has_corrupted_headers:
            skills_score -= PENALTY_CORRUPTED_HEADER
        if rejected_span_count:
            skills_score -= PENALTY_REJECTED_SPAN * min(rejected_span_count, 4)

        # Projects confidence
        if projects:
            projects_score = SCORE_GOOD if not parse_result.has_corrupted_headers else SCORE_MODERATE
            projects_rationale = f"{len(projects)} verified project entry/entries extracted."
        elif "projects" in parse_result.sections_present:
            projects_score = SCORE_LOW
            projects_rationale = "Projects section present but no project entries verified."
        else:
            projects_score = SCORE_LOW
            projects_rationale = "No projects section detected in resume."

        # Internships confidence: absence of an internship section is valid for students.
        if internships:
            internships_score = SCORE_GOOD
            internships_rationale = f"{len(internships)} verified internship/experience entry/entries."
        elif "experience" not in parse_result.sections_present and not parse_result.has_corrupted_headers:
            internships_score = SCORE_GOOD
            internships_rationale = "No experience section declared; treated as no internship listed."
        else:
            internships_score = SCORE_MODERATE
            internships_rationale = "Experience section missing due to unusual layout or unverified entry."

        # Links confidence
        if not links:
            links_score = SCORE_MODERATE
            links_rationale = "No profile link found in resume."
        else:
            links_score = SCORE_FULL
            if "malformed_link" in flag_codes:
                links_score -= PENALTY_MALFORMED_LINK
            if "shared_link_template" in flag_codes:
                links_score -= PENALTY_SHARED_LINK
            links_rationale = (
                f"{len(links)} link(s) checked; "
                f"malformed={'yes' if 'malformed_link' in flag_codes else 'no'}, "
                f"shared={'yes' if 'shared_link_template' in flag_codes else 'no'}."
            )

        # CGPA confidence
        if cgpa.resume_cgpa is None:
            cgpa_score = SCORE_MODERATE
            cgpa_rationale = "Resume CGPA missing; using registration-form CGPA."
        elif cgpa.has_mismatch:
            cgpa_score = SCORE_FULL - PENALTY_CGPA_MISMATCH
            cgpa_rationale = (
                f"Resume/form CGPA mismatch (abs diff {cgpa.abs_diff:.2f}); "
                "using lower value pending verification."
            )
        else:
            cgpa_score = SCORE_FULL
            cgpa_rationale = "Resume CGPA matches registration-form CGPA exactly."

        # Contact & identity confidence
        identity_score = SCORE_FULL
        if "missing_email_on_resume" in flag_codes:
            identity_score -= PENALTY_MISSING_EMAIL
        if "email_mismatch" in flag_codes:
            identity_score -= PENALTY_EMAIL_MISMATCH
        if "shared_email_template" in flag_codes:
            identity_score -= PENALTY_SHARED_EMAIL
        if "candidate_name_mismatch" in flag_codes:
            identity_score -= PENALTY_NAME_MISMATCH
        if "other_candidate_name_present" in flag_codes:
            identity_score -= PENALTY_OTHER_CANDIDATE_NAME
        identity_rationale = "Local identity consistency check against registration form."

        field_scores = [
            FieldConfidence(
                field_name="skills",
                score=_clamp_score(skills_score),
                is_heuristic=True,
                rationale=skills_rationale,
            ),
            FieldConfidence(
                field_name="projects",
                score=_clamp_score(projects_score),
                is_heuristic=True,
                rationale=projects_rationale,
            ),
            FieldConfidence(
                field_name="internships",
                score=_clamp_score(internships_score),
                is_heuristic=True,
                rationale=internships_rationale,
            ),
            FieldConfidence(
                field_name="links",
                score=_clamp_score(links_score),
                is_heuristic=True,
                rationale=links_rationale,
            ),
            FieldConfidence(
                field_name="cgpa",
                score=_clamp_score(cgpa_score),
                is_heuristic=True,
                rationale=cgpa_rationale,
            ),
            FieldConfidence(
                field_name="contact_identity",
                score=_clamp_score(identity_score),
                is_heuristic=True,
                rationale=identity_rationale,
            ),
        ]

    weighted_sum = sum(
        fc.score * FIELD_CONFIDENCE_WEIGHTS[fc.field_name] for fc in field_scores
    )
    overall_confidence = _clamp_score(weighted_sum)

    review_reasons: list[str] = []
    for flag in flags:
        if flag.requires_review:
            review_reasons.append(f"{flag.flag_code}: {flag.reason}")

    if overall_confidence < min_profile_confidence:
        review_reasons.append(
            f"low_overall_confidence: Heuristic overall confidence {overall_confidence:.2f} "
            f"is below threshold {min_profile_confidence:.2f}."
        )
    for fc in field_scores:
        if fc.score < min_field_confidence:
            review_reasons.append(
                f"low_field_confidence:{fc.field_name}: Field confidence {fc.score:.2f} "
                f"is below threshold {min_field_confidence:.2f}."
            )

    # Deduplicate preserving deterministic order
    unique_reasons = list(dict.fromkeys(review_reasons))
    needs_review = bool(unique_reasons)
    return field_scores, overall_confidence, needs_review, unique_reasons
