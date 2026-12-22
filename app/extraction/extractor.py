"""Single-resume orchestration turning raw bytes into a verified ``ResumeProfile``."""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import UTC, datetime

from app.config import Settings
from app.extraction.quality import (
    DatasetCrossReferenceIndex,
    check_contact_and_identity,
    check_prompt_injections,
    check_resume_usability,
    compute_confidences_and_review,
    extract_cgpa_evidence,
    extract_link_evidences,
)
from app.extraction.spans import index_resume_lines, resolve_quote_span
from app.ingestion.parsers import sha256_bytes
from app.models.profiles import (
    DEMONSTRATED_SECTIONS,
    PROFILE_SCHEMA_VERSION,
    EvidenceSpan,
    ExtractionStatus,
    InternshipEvidence,
    ProcessingMetadata,
    ProfileReviewFlag,
    ProjectEvidence,
    ResumeProfile,
    SkillEvidence,
    verify_all_profile_spans,
)
from app.models.records import CandidateRecord
from app.services.llm_client import (
    BaseResumeLLMClient,
    canonicalize_skill,
    prepare_pii_minimized_excerpt,
)


def _merge_verified_skills(
    raw_verified: list[tuple[str, str, EvidenceSpan]],
) -> list[SkillEvidence]:
    """Group verified skill spans by canonical name and enforce demonstration rules."""
    grouped: dict[str, list[tuple[str, EvidenceSpan]]] = defaultdict(list)
    for raw_name, canonical, span in raw_verified:
        grouped[canonical].append((raw_name, span))

    skills: list[SkillEvidence] = []
    for canonical in sorted(grouped):
        entries = grouped[canonical]
        spans = [span for _, span in entries]
        display_name = entries[0][0]

        listed = any(span.evidence_type == "skill_listed" for span in spans)
        demo_sections = sorted(
            {
                span.section
                for span in spans
                if span.evidence_type == "skill_demonstrated"
                and span.section in DEMONSTRATED_SECTIONS
            }
        )
        is_demonstrated = bool(demo_sections)
        confidence = max(span.confidence for span in spans)

        skills.append(
            SkillEvidence(
                skill_name=display_name,
                canonical_name=canonical,
                is_demonstrated=is_demonstrated,
                listed_in_skills_section=listed,
                demonstrated_in_sections=demo_sections,
                evidence_spans=spans,
                confidence=confidence,
            )
        )
    return skills


def extract_resume_profile(
    *,
    candidate: CandidateRecord,
    source_file: str,
    raw_bytes: bytes,
    cross_ref: DatasetCrossReferenceIndex,
    llm_client: BaseResumeLLMClient,
    prompt_version: str,
    prompt_text: str,
    prompt_sha256: str,
    settings: Settings,
) -> ResumeProfile:
    """Extract, ground, verify, and score a single candidate resume.

    Every claim returned by ``llm_client`` is treated as untrusted until resolved back
    to an exact character slice inside the unmodified decoded resume text. Claims that
    fail exact matching or reference injection-flagged lines are rejected.
    """
    started = time.perf_counter()
    source_sha256 = sha256_bytes(raw_bytes)
    flags: list[ProfileReviewFlag] = []

    try:
        original_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        original_text = raw_bytes.decode("utf-8", errors="replace")
        flags.append(
            ProfileReviewFlag(
                flag_code="invalid_utf8_encoding",
                severity="high",
                requires_review=True,
                reason="Resume file contained invalid UTF-8 bytes; decoded with replacement chars.",
            )
        )

    parse_result = index_resume_lines(original_text)
    is_empty, is_nearly_empty, usability_flags = check_resume_usability(original_text, parse_result)
    flags.extend(usability_flags)
    is_unusable = is_empty or is_nearly_empty

    # Deterministic local extraction always runs first (CGPA, links, identity, security).
    cgpa_evidence, cgpa_flags = extract_cgpa_evidence(original_text, parse_result, candidate.cgpa)
    flags.extend(cgpa_flags)

    link_evidences, link_flags = extract_link_evidences(
        original_text, parse_result, cross_ref.shared_links
    )
    flags.extend(link_flags)

    identity_flags = check_contact_and_identity(original_text, parse_result, candidate, cross_ref)
    flags.extend(identity_flags)

    injection_flags = check_prompt_injections(original_text, parse_result)
    flags.extend(injection_flags)

    verified_skill_entries: list[tuple[str, str, EvidenceSpan]] = []
    projects: list[ProjectEvidence] = []
    internships: list[InternshipEvidence] = []
    rejected_span_count = 0
    llm_called = False
    pii_redacted = False
    status: ExtractionStatus

    if is_unusable:
        status = "unusable"
    else:
        excerpt = prepare_pii_minimized_excerpt(parse_result)
        pii_redacted = excerpt.pii_redacted
        if not excerpt.lines:
            # Non-empty text with zero usable body lines (e.g., heavily broken layout).
            status = "partial"
            flags.append(
                ProfileReviewFlag(
                    flag_code="no_extractable_body_content",
                    severity="high",
                    requires_review=True,
                    reason="No extractable skills, projects, or experience lines were identified.",
                )
            )
        else:
            llm_called = True
            payload = llm_client.extract(excerpt, prompt_text)

            # Independently verify every skill claim returned by the provider.
            for claim in payload.skills:
                line = parse_result.get_line(claim.line_id)
                if line is None or line.is_injection_line:
                    rejected_span_count += 1
                    continue
                # Enforce business rule: never allow "skill_demonstrated" outside projects/exp.
                evidence_type = claim.evidence_type
                if evidence_type == "skill_demonstrated" and line.section not in DEMONSTRATED_SECTIONS:
                    rejected_span_count += 1
                    continue
                span = resolve_quote_span(
                    original_text,
                    claim.quote,
                    section=line.section,
                    evidence_type=evidence_type,
                    confidence=claim.confidence,
                    parse_result=parse_result,
                    line_id=claim.line_id,
                )
                if span is None:
                    rejected_span_count += 1
                    continue
                canonical = canonicalize_skill(claim.skill_name)
                verified_skill_entries.append((claim.skill_name.strip(), canonical, span))

            # Independently verify every project claim.
            for proj in payload.projects:
                line = parse_result.get_line(proj.line_id)
                if line is None or line.is_injection_line:
                    rejected_span_count += 1
                    continue
                span = resolve_quote_span(
                    original_text,
                    proj.quote,
                    section=line.section,
                    evidence_type="project",
                    confidence=proj.confidence,
                    parse_result=parse_result,
                    line_id=proj.line_id,
                )
                if span is None:
                    rejected_span_count += 1
                    continue
                projects.append(
                    ProjectEvidence(
                        title=proj.title.strip(),
                        summary=proj.summary.strip(),
                        skills_mentioned=[canonicalize_skill(s) for s in proj.skills_mentioned],
                        evidence=span,
                        confidence=proj.confidence,
                    )
                )

            # Independently verify every internship / experience claim.
            for intern in payload.internships:
                line = parse_result.get_line(intern.line_id)
                if line is None or line.is_injection_line:
                    rejected_span_count += 1
                    continue
                span = resolve_quote_span(
                    original_text,
                    intern.quote,
                    section=line.section,
                    evidence_type="internship",
                    confidence=intern.confidence,
                    parse_result=parse_result,
                    line_id=intern.line_id,
                )
                if span is None:
                    rejected_span_count += 1
                    continue
                internships.append(
                    InternshipEvidence(
                        role=intern.role.strip(),
                        organization=intern.organization.strip(),
                        duration=intern.duration.strip() if intern.duration else None,
                        summary=intern.summary.strip(),
                        skills_mentioned=[canonicalize_skill(s) for s in intern.skills_mentioned],
                        evidence=span,
                        confidence=intern.confidence,
                    )
                )

            if rejected_span_count > 0:
                flags.append(
                    ProfileReviewFlag(
                        flag_code="unverified_llm_spans_rejected",
                        severity="warning",
                        requires_review=True,
                        reason=(
                            f"Rejected {rejected_span_count} provider claim(s) that failed exact "
                            "character-offset verification against the source resume."
                        ),
                    )
                )

            if not verified_skill_entries and not projects and not internships:
                status = "partial"
                flags.append(
                    ProfileReviewFlag(
                        flag_code="no_extractable_body_content",
                        severity="high",
                        requires_review=True,
                        reason="Provider returned zero verifiable skills, projects, or internships.",
                    )
                )
            elif parse_result.has_corrupted_headers or rejected_span_count > 0:
                status = "partial"
            else:
                status = "extracted"

    skills = _merge_verified_skills(verified_skill_entries)

    field_confidences, overall_confidence, needs_review, review_reasons = (
        compute_confidences_and_review(
            is_unusable=is_unusable,
            parse_result=parse_result,
            skills=skills,
            projects=projects,
            internships=internships,
            links=link_evidences,
            cgpa=cgpa_evidence,
            flags=flags,
            rejected_span_count=rejected_span_count,
            min_profile_confidence=settings.min_profile_confidence,
            min_field_confidence=settings.min_field_confidence,
        )
    )

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)

    profile = ResumeProfile(
        candidate_id=candidate.candidate_id,
        source_file=source_file,
        source_sha256=source_sha256,
        schema_version=PROFILE_SCHEMA_VERSION,
        extraction_status=status,
        skills=skills,
        projects=projects,
        internships=internships,
        links=link_evidences,
        cgpa=cgpa_evidence,
        field_confidences=field_confidences,
        overall_confidence=overall_confidence,
        confidence_is_heuristic=True,
        needs_human_review=needs_review,
        review_reasons=review_reasons,
        quality_flags=flags,
        processing=ProcessingMetadata(
            provider_name=llm_client.provider_name,
            model_name=llm_client.model_name,
            prompt_version=prompt_version,
            prompt_sha256=prompt_sha256,
            processed_at=datetime.now(UTC),
            latency_ms=elapsed_ms,
            llm_called=llm_called,
            pii_redacted_for_llm=pii_redacted,
            evidence_spans_total=0,
            evidence_spans_verified=0,
            evidence_spans_rejected=rejected_span_count,
        ),
    )

    # Final hard invariant check: every attached span must slice identically out of raw text.
    total_spans = len(profile.iter_all_evidence_spans())
    verified_count, failures = verify_all_profile_spans(profile, original_text)
    if failures:
        raise ValueError(
            f"Profile span verification failed for {candidate.candidate_id}: {failures[0]}"
        )

    final_processing = profile.processing.model_copy(
        update={
            "evidence_spans_total": total_spans,
            "evidence_spans_verified": verified_count,
        }
    )
    return profile.model_copy(update={"processing": final_processing})
