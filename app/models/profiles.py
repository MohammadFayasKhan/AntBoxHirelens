"""Strict Pydantic v2 models for Phase 2 evidence-backed resume profiles."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.models.records import StrictModel

PROFILE_SCHEMA_VERSION = "2.0.0"
CGPA_EQUALITY_TOLERANCE = 1e-6

# Sections accepted as proof that a skill was actively applied rather than merely listed.
DEMONSTRATED_SECTIONS = frozenset({"projects", "experience"})

EvidenceType = Literal[
    "skill_listed",
    "skill_demonstrated",
    "project",
    "internship",
    "link",
    "cgpa",
    "contact",
    "anomaly",
]

ReviewSeverity = Literal["info", "warning", "high", "critical"]

ExtractionStatus = Literal["extracted", "partial", "unusable", "failed"]

ConfidenceFieldName = Literal[
    "skills",
    "projects",
    "internships",
    "links",
    "cgpa",
    "contact_identity",
]

LinkPlatform = Literal["github", "linkedin", "gitlab", "bitbucket", "portfolio", "other"]


class EvidenceSpan(StrictModel):
    """Exact character slice in the unmodified decoded resume text.

    Offsets are always computed against the raw decoded file text (never a stripped or
    normalized copy) so reviewers and automated evals can slice directly into the source
    file and confirm ``original_text[start_char:end_char] == quote``.
    """

    quote: str = Field(min_length=1)
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)
    section: str = Field(min_length=1)
    evidence_type: EvidenceType
    confidence: float = Field(ge=0.0, le=1.0)
    line_id: str | None = None

    @model_validator(mode="after")
    def _validate_span_bounds(self) -> EvidenceSpan:
        if self.end_char <= self.start_char:
            raise ValueError("end_char must be strictly greater than start_char")
        if (self.end_char - self.start_char) != len(self.quote):
            raise ValueError(
                "Span length (end_char - start_char) must equal len(quote) exactly"
            )
        return self

    def verify_against(self, original_text: str) -> bool:
        """Return True only when slicing the original text reproduces ``quote`` verbatim."""
        if self.end_char > len(original_text):
            return False
        return original_text[self.start_char : self.end_char] == self.quote


class SkillEvidence(StrictModel):
    """A single skill claim backed by one or more verified source spans.

    Per ``labels/dev/README.md``, listing a skill under ``SKILLS`` is preserved for
    completeness but does NOT count as demonstrated experience. ``is_demonstrated`` can
    only be True when at least one ``skill_demonstrated`` span comes from a project or
    experience/internship section.
    """

    skill_name: str = Field(min_length=1)
    canonical_name: str = Field(min_length=1)
    is_demonstrated: bool
    listed_in_skills_section: bool
    demonstrated_in_sections: list[str] = Field(default_factory=list)
    evidence_spans: list[EvidenceSpan] = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _enforce_demonstration_rule(self) -> SkillEvidence:
        has_demo_span = any(
            span.evidence_type == "skill_demonstrated" and span.section in DEMONSTRATED_SECTIONS
            for span in self.evidence_spans
        )
        if self.is_demonstrated and not has_demo_span:
            raise ValueError(
                "is_demonstrated=True requires at least one skill_demonstrated span "
                "from a projects or experience section"
            )
        return self


class ProjectEvidence(StrictModel):
    """A project entry extracted from the resume with its verbatim line evidence."""

    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    skills_mentioned: list[str] = Field(default_factory=list)
    evidence: EvidenceSpan
    confidence: float = Field(ge=0.0, le=1.0)


class InternshipEvidence(StrictModel):
    """An internship or work experience entry backed by verbatim source text."""

    role: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    duration: str | None = None
    summary: str = Field(min_length=1)
    skills_mentioned: list[str] = Field(default_factory=list)
    evidence: EvidenceSpan
    confidence: float = Field(ge=0.0, le=1.0)


class LinkEvidence(StrictModel):
    """A profile or project link extracted deterministically from local resume text."""

    raw_url: str = Field(min_length=1)
    canonical_url: str | None = None
    platform: LinkPlatform
    is_valid: bool
    malformed_reasons: list[str] = Field(default_factory=list)
    is_shared_across_candidates: bool = False
    evidence: EvidenceSpan
    confidence: float = Field(ge=0.0, le=1.0)


class CGPAEvidence(StrictModel):
    """Registration-form CGPA reconciled deterministically against stated resume CGPA.

    When both values exist and disagree, the hiring team's rule (see
    ``labels/dev/README.md``) uses the lower value until a human verifies the transcript.
    Both original numbers and the mismatch flag are preserved for auditability.
    """

    form_cgpa: float = Field(ge=0.0, le=10.0)
    resume_cgpa: float | None = Field(default=None, ge=0.0, le=10.0)
    effective_cgpa: float = Field(ge=0.0, le=10.0)
    has_mismatch: bool
    abs_diff: float | None = Field(default=None, ge=0.0)
    evidence: EvidenceSpan | None = None
    confidence: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _enforce_effective_cgpa_rule(self) -> CGPAEvidence:
        expected = (
            min(self.form_cgpa, self.resume_cgpa)
            if self.resume_cgpa is not None
            else self.form_cgpa
        )
        if abs(self.effective_cgpa - expected) > CGPA_EQUALITY_TOLERANCE:
            raise ValueError(
                f"effective_cgpa ({self.effective_cgpa}) must equal min(form, resume) ({expected})"
            )
        return self


class FieldConfidence(StrictModel):
    """Heuristic confidence score for one logical section of a resume profile."""

    field_name: ConfidenceFieldName
    score: float = Field(ge=0.0, le=1.0)
    is_heuristic: bool = True
    rationale: str = Field(min_length=1)


class ProfileReviewFlag(StrictModel):
    """Deterministic quality, security, or identity flag attached to a profile."""

    flag_code: str = Field(min_length=1)
    severity: ReviewSeverity
    requires_review: bool
    reason: str = Field(min_length=1)
    evidence: EvidenceSpan | None = None


class ProcessingMetadata(StrictModel):
    """Provenance and execution metadata for one resume extraction call."""

    provider_name: str = Field(min_length=1)
    model_name: str = Field(min_length=1)
    prompt_version: str = Field(min_length=1)
    prompt_sha256: str = Field(min_length=64, max_length=64)
    processed_at: datetime
    latency_ms: float = Field(ge=0.0)
    llm_called: bool
    pii_redacted_for_llm: bool
    evidence_spans_total: int = Field(ge=0)
    evidence_spans_verified: int = Field(ge=0)
    evidence_spans_rejected: int = Field(ge=0)


class ResumeProfile(StrictModel):
    """Complete typed, evidence-backed candidate profile derived from a single resume."""

    candidate_id: str = Field(min_length=1)
    source_file: str = Field(min_length=1)
    source_sha256: str = Field(min_length=64, max_length=64)
    schema_version: str = PROFILE_SCHEMA_VERSION
    extraction_status: ExtractionStatus

    skills: list[SkillEvidence] = Field(default_factory=list)
    projects: list[ProjectEvidence] = Field(default_factory=list)
    internships: list[InternshipEvidence] = Field(default_factory=list)
    links: list[LinkEvidence] = Field(default_factory=list)
    cgpa: CGPAEvidence

    field_confidences: list[FieldConfidence] = Field(default_factory=list)
    overall_confidence: float = Field(ge=0.0, le=1.0)
    confidence_is_heuristic: bool = True

    needs_human_review: bool
    review_reasons: list[str] = Field(default_factory=list)
    quality_flags: list[ProfileReviewFlag] = Field(default_factory=list)
    processing: ProcessingMetadata

    def iter_all_evidence_spans(self) -> list[EvidenceSpan]:
        """Collect every attached evidence span across all sections and quality flags."""
        spans: list[EvidenceSpan] = []
        for skill in self.skills:
            spans.extend(skill.evidence_spans)
        for project in self.projects:
            spans.append(project.evidence)
        for internship in self.internships:
            spans.append(internship.evidence)
        for link in self.links:
            spans.append(link.evidence)
        if self.cgpa.evidence is not None:
            spans.append(self.cgpa.evidence)
        for flag in self.quality_flags:
            if flag.evidence is not None:
                spans.append(flag.evidence)
        return spans


def verify_all_profile_spans(profile: ResumeProfile, original_text: str) -> tuple[int, list[str]]:
    """Verify every span in ``profile`` matches the unmodified ``original_text``.

    Returns ``(verified_count, failure_descriptions)`` without leaking raw resume text
    beyond short diagnostic context.
    """
    verified = 0
    failures: list[str] = []
    for index, span in enumerate(profile.iter_all_evidence_spans()):
        if span.verify_against(original_text):
            verified += 1
        else:
            failures.append(
                f"Span #{index} ({span.evidence_type} in {span.section}, "
                f"line={span.line_id}, [{span.start_char}:{span.end_char}]) failed exact match"
            )
    return verified, failures


# --- Wire-contract models shared by Mock and Gemini LLM providers ---


class LLMSkillClaim(StrictModel):
    """Unverified skill claim returned by an LLM provider before local span grounding."""

    skill_name: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    line_id: str = Field(min_length=1)
    section: str = Field(min_length=1)
    evidence_type: Literal["skill_listed", "skill_demonstrated"]
    confidence: float = Field(ge=0.0, le=1.0)


class LLMProjectClaim(StrictModel):
    """Unverified project claim returned by an LLM provider before local span grounding."""

    title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    skills_mentioned: list[str] = Field(default_factory=list)
    quote: str = Field(min_length=1)
    line_id: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)


class LLMInternshipClaim(StrictModel):
    """Unverified internship claim returned by an LLM provider before local span grounding."""

    role: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    duration: str | None = None
    summary: str = Field(min_length=1)
    skills_mentioned: list[str] = Field(default_factory=list)
    quote: str = Field(min_length=1)
    line_id: str = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)


class LLMExtractionPayload(StrictModel):
    """Strict JSON contract enforced on every LLM provider response."""

    skills: list[LLMSkillClaim] = Field(default_factory=list)
    projects: list[LLMProjectClaim] = Field(default_factory=list)
    internships: list[LLMInternshipClaim] = Field(default_factory=list)


class ResumeExtractionReport(StrictModel):
    """Strictly aggregate, zero-PII extraction quality report."""

    schema_version: str
    run_key: str = Field(min_length=64, max_length=64)
    dataset_fingerprint_sha256: str = Field(min_length=64, max_length=64)
    provider_name: str
    model_name: str
    prompt_version: str
    prompt_sha256: str = Field(min_length=64, max_length=64)
    confidence_methodology: dict[str, Any]
    totals: dict[str, int]
    status_breakdown: dict[str, int]
    field_completeness: dict[str, Any]
    confidence_summary: dict[str, Any]
    evidence_validation: dict[str, Any]
    review_queue_summary: dict[str, Any]
    anomalies_detected: dict[str, int]
    privacy_controls: dict[str, Any]
    contains_pii: bool = False
