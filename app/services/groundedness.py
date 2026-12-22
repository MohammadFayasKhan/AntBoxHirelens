"""Independent groundedness validator verifying every shortlist citation on disk/DB.

No claim enters a completed shortlist unless its quote matches the unmodified source
text at the exact ``[start_char:end_char]`` slice. Resume skill/project/internship
citations are also barred from referencing the listed-only ``skills`` section.
"""

from __future__ import annotations

from pathlib import Path

from app.models.profiles import DEMONSTRATED_SECTIONS
from app.models.shortlist import EvidenceCitation, RankedCandidate, ShortlistReason


def validate_citation(
    citation: EvidenceCitation,
    *,
    data_dir: Path,
    sprint_notes_by_candidate: dict[str, str],
    resume_cache: dict[str, str] | None = None,
) -> tuple[bool, str | None]:
    """Verify one ``EvidenceCitation`` against unmodified source text or sprint note."""
    if citation.source_type == "resume":
        if citation.section not in DEMONSTRATED_SECTIONS:
            return (
                False,
                f"Resume citation for {citation.candidate_id} references non-demonstrated "
                f"section '{citation.section}'.",
            )
        source_path = data_dir / citation.source_id
        if not source_path.exists():
            return False, f"Resume source file missing: {citation.source_id}"
        cache_key = str(source_path)
        if resume_cache is not None and cache_key in resume_cache:
            original_text = resume_cache[cache_key]
        else:
            original_text = source_path.read_bytes().decode("utf-8", errors="replace")
            if resume_cache is not None:
                resume_cache[cache_key] = original_text
        if citation.end_char > len(original_text):
            return False, f"Citation offset out of bounds for {citation.source_id}."
        if original_text[citation.start_char : citation.end_char] != citation.quote:
            return False, f"Citation quote mismatch for {citation.source_id} ({citation.claim})."
        return True, None

    if citation.source_type == "sprint_note":
        note = sprint_notes_by_candidate.get(citation.candidate_id)
        if note is None:
            return False, f"Sprint note missing for candidate {citation.candidate_id}."
        if citation.end_char > len(note):
            return False, f"Sprint note offset out of bounds for {citation.candidate_id}."
        if note[citation.start_char : citation.end_char] != citation.quote:
            return False, f"Sprint note quote mismatch for {citation.candidate_id}."
        return True, None

    return False, f"Unsupported citation source_type: {citation.source_type!r}"


def validate_and_filter_reasons(
    reasons: list[ShortlistReason],
    *,
    data_dir: Path,
    sprint_notes_by_candidate: dict[str, str],
    resume_cache: dict[str, str] | None = None,
) -> tuple[list[ShortlistReason], list[str]]:
    """Verify every citation; drop unverified citations and any unsupported reason."""
    verified_reasons: list[ShortlistReason] = []
    errors: list[str] = []

    for reason in reasons:
        kept_citations: list[EvidenceCitation] = []
        for citation in reason.citations:
            ok, err = validate_citation(
                citation,
                data_dir=data_dir,
                sprint_notes_by_candidate=sprint_notes_by_candidate,
                resume_cache=resume_cache,
            )
            if ok:
                kept_citations.append(citation.model_copy(update={"verified": True}))
            elif err is not None:
                errors.append(err)
        if kept_citations:
            verified_reasons.append(reason.model_copy(update={"citations": kept_citations}))
        else:
            errors.append(f"Dropped unsupported reason: {reason.summary}")

    return verified_reasons, errors


def validate_shortlist_groundedness(
    shortlist: list[RankedCandidate],
    *,
    data_dir: Path,
    sprint_notes_by_candidate: dict[str, str],
) -> tuple[list[RankedCandidate], int, int, list[str]]:
    """Validate all citations across the shortlist, returning clean verified candidates."""
    resume_cache: dict[str, str] = {}
    validated_candidates: list[RankedCandidate] = []
    total_citations = 0
    verified_citations = 0
    all_errors: list[str] = []

    for candidate in shortlist:
        total_citations += sum(len(r.citations) for r in candidate.reasons)
        clean_reasons, errs = validate_and_filter_reasons(
            candidate.reasons,
            data_dir=data_dir,
            sprint_notes_by_candidate=sprint_notes_by_candidate,
            resume_cache=resume_cache,
        )
        verified_citations += sum(len(r.citations) for r in clean_reasons)
        all_errors.extend(errs)
        validated_candidates.append(candidate.model_copy(update={"reasons": clean_reasons}))

    return validated_candidates, verified_citations, total_citations, all_errors
