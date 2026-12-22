"""Strict Pydantic v2 schemas for Phase 3 requirements, eligibility, ranking, and traces."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import Field, model_validator

from app.models.records import StrictModel

SHORTLIST_SCHEMA_VERSION = "3.0.0"

RequirementDocType = Literal["jd", "email", "slack", "call_transcript", "inline", "unknown"]
CGPAPolicy = Literal["minimum", "no_filter", "missing", "contradicted"]
WorkArrangement = Literal["remote", "onsite", "hybrid", "missing", "contradicted"]
RunStatus = Literal["completed", "clarification_required", "failed"]
StepStatus = Literal["ok", "skipped", "clarification_required", "failed"]
CitationSourceType = Literal["resume", "sprint_note"]
ReasonType = Literal[
    "must_have_skill",
    "nice_to_have_skill",
    "project",
    "internship",
    "career_sprint",
]


class RequirementClause(StrictModel):
    """Exact substring from a partner requirement document backing an extracted rule.

    Preserving character offsets lets reviewers verify that every parsed eligibility
    constraint or contradiction comes verbatim from the partner's document.
    """

    field_name: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)
    source_doc_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_offsets(self) -> RequirementClause:
        if self.end_char <= self.start_char:
            raise ValueError("end_char must be strictly greater than start_char")
        if (self.end_char - self.start_char) != len(self.quote):
            raise ValueError("RequirementClause span length must equal len(quote)")
        return self


class RequirementContradiction(StrictModel):
    """Two or more mutually incompatible clauses found inside a partner requirement."""

    field_name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    clauses: list[RequirementClause] = Field(min_length=2)


class NormalizedRequirement(StrictModel):
    """Typed, provenance-backed representation of a partner hiring requirement.

    When contradictions or missing critical fields exist, ``needs_clarification`` is
    True and the agent must ask exactly one targeted question rather than guessing.
    """

    requirement_id: str = Field(min_length=1)
    source_doc_id: str = Field(min_length=1)
    doc_type: RequirementDocType
    partner_name: str | None = None
    role_title: str = Field(min_length=1)

    must_have_skills: list[str] = Field(default_factory=list)
    nice_to_have_skills: list[str] = Field(default_factory=list)
    eligible_batches: list[int] = Field(default_factory=list)

    min_cgpa: float | None = Field(default=None, ge=0.0, le=10.0)
    cgpa_policy: CGPAPolicy
    work_arrangement: WorkArrangement
    work_location: str | None = None
    start_date: date | None = None
    other_constraints: list[str] = Field(default_factory=list)

    source_clauses: list[RequirementClause] = Field(default_factory=list)
    contradictions: list[RequirementContradiction] = Field(default_factory=list)
    missing_critical_fields: list[str] = Field(default_factory=list)

    needs_clarification: bool
    clarifying_question: str | None = None
    unresolved_rule: str | None = None

    raw_text: str
    source_sha256: str = Field(min_length=64, max_length=64)

    @model_validator(mode="after")
    def _validate_clarification_question(self) -> NormalizedRequirement:
        if self.needs_clarification:
            if not self.clarifying_question or not self.clarifying_question.strip():
                raise ValueError(
                    "needs_clarification=True requires a non-empty clarifying_question"
                )
            question = self.clarifying_question.strip()
            if not question.endswith("?") or question.count("?") != 1:
                raise ValueError(
                    "clarifying_question must be exactly one question ending with '?'"
                )
        return self


class EligibilityDecision(StrictModel):
    """Per-candidate outcome from deterministic SQL/code hard eligibility checks.

    Prompt-injection warnings are recorded for transparency only and are never treated
    as an automatic disqualification reason.
    """

    candidate_id: str = Field(min_length=1)
    is_eligible: bool
    excluded_for_review: bool
    batch_passed: bool
    cgpa_passed: bool
    location_passed: bool
    availability_passed: bool
    form_cgpa: float = Field(ge=0.0, le=10.0)
    resume_cgpa: float | None = Field(default=None, ge=0.0, le=10.0)
    effective_cgpa: float = Field(ge=0.0, le=10.0)
    missing_resume_cgpa: bool
    prompt_injection_flagged: bool
    rejection_reasons: list[str] = Field(default_factory=list)


class EvidenceCitation(StrictModel):
    """Exact citation linking a shortlist claim back to a resume or sprint note."""

    candidate_id: str = Field(min_length=1)
    source_type: CitationSourceType
    source_id: str = Field(min_length=1)
    claim: str = Field(min_length=1)
    quote: str = Field(min_length=1)
    start_char: int = Field(ge=0)
    end_char: int = Field(gt=0)
    section: str = Field(min_length=1)
    verified: bool = False

    @model_validator(mode="after")
    def _validate_citation_offsets(self) -> EvidenceCitation:
        if self.end_char <= self.start_char:
            raise ValueError("end_char must be strictly greater than start_char")
        if (self.end_char - self.start_char) != len(self.quote):
            raise ValueError("EvidenceCitation span length must equal len(quote)")
        return self


class ShortlistReason(StrictModel):
    """Human-readable justification backed by at least one exact evidence citation."""

    summary: str = Field(min_length=1)
    reason_type: ReasonType
    citations: list[EvidenceCitation] = Field(min_length=1)


class ScoreBreakdown(StrictModel):
    """Transparent decomposition of a candidate's deterministic ranking score."""

    must_have_score: float = Field(ge=0.0, le=1.0)
    must_have_weight: float = Field(ge=0.0, le=1.0)
    must_have_matched: list[str] = Field(default_factory=list)
    must_have_total: int = Field(ge=0)

    nice_to_have_score: float = Field(ge=0.0, le=1.0)
    nice_to_have_weight: float = Field(ge=0.0, le=1.0)
    nice_to_have_matched: list[str] = Field(default_factory=list)
    nice_to_have_total: int = Field(ge=0)

    sprint_score_normalized: float = Field(ge=0.0, le=1.0)
    sprint_weight: float = Field(ge=0.0, le=1.0)
    sprint_raw_score: int | None = Field(default=None, ge=0, le=100)
    sprint_used_cohort_median: bool
    cohort_median_sprint_score: float = Field(ge=0.0, le=100.0)

    total_score: float = Field(ge=0.0, le=1.0)


class RankedCandidate(StrictModel):
    """One shortlisted candidate with transparent score breakdown and cited reasons."""

    rank: int = Field(ge=1, le=10)
    candidate_id: str = Field(min_length=1)
    effective_cgpa: float = Field(ge=0.0, le=10.0)
    batch: int
    city: str
    available_from: date
    score_breakdown: ScoreBreakdown
    reasons: list[ShortlistReason] = Field(default_factory=list)
    prompt_injection_flagged: bool = False


class TraceStep(StrictModel):
    """One recorded step inside an execution trace (zero PII)."""

    step_name: str = Field(min_length=1)
    tool_or_service: str = Field(min_length=1)
    status: StepStatus
    latency_ms: float = Field(ge=0.0)
    details: dict[str, Any] = Field(default_factory=dict)


class ExecutionTrace(StrictModel):
    """Complete execution trace persisted for every completed, clarified, or failed run."""

    run_id: str = Field(min_length=1)
    timestamp: datetime
    requirement_id: str = Field(min_length=1)
    status: RunStatus
    steps: list[TraceStep] = Field(default_factory=list)
    tools_called: list[str] = Field(default_factory=list)
    candidates_considered: int = Field(default=0, ge=0)
    candidates_eligible: int = Field(default=0, ge=0)
    candidates_excluded_review: int = Field(default=0, ge=0)
    candidates_shortlisted: int = Field(default=0, ge=0)
    provider_name: str = "deterministic_offline"
    model_name: str | None = None
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    total_latency_ms: float = Field(default=0.0, ge=0.0)
    errors: list[str] = Field(default_factory=list)


class ShortlistRequest(StrictModel):
    """API request accepting either a stored ``requirement_id`` or inline text."""

    requirement_id: str | None = None
    requirement_text: str | None = None
    max_candidates: int = Field(default=10, ge=1, le=10)

    @model_validator(mode="after")
    def _validate_single_source(self) -> ShortlistRequest:
        has_id = bool(self.requirement_id and self.requirement_id.strip())
        has_text = bool(self.requirement_text and self.requirement_text.strip())
        if has_id == has_text:
            raise ValueError(
                "Provide exactly one of requirement_id or requirement_text"
            )
        return self


class ShortlistResponse(StrictModel):
    """Typed response returned by ``ShortlistAgent`` and ``POST /shortlist``."""

    status: RunStatus
    run_id: str = Field(min_length=1)
    trace_id: str = Field(min_length=1)
    requirement_id: str = Field(min_length=1)

    normalized_requirement: NormalizedRequirement | None = None
    candidates_considered: int = Field(default=0, ge=0)
    candidates_eligible: int = Field(default=0, ge=0)
    candidates_requiring_review: int = Field(default=0, ge=0)

    shortlist: list[RankedCandidate] = Field(default_factory=list)
    eligibility_decisions: list[EligibilityDecision] = Field(default_factory=list)

    clarifying_question: str | None = None
    unresolved_rule: str | None = None
    contradictions: list[RequirementContradiction] = Field(default_factory=list)
    missing_critical_fields: list[str] = Field(default_factory=list)

    error_code: str | None = None
    error_message: str | None = None


class HealthResponse(StrictModel):
    """Typed health status returned by ``GET /health``."""

    status: Literal["ok", "degraded"]
    schema_version: str
    database_ready: bool
    candidates_count: int = Field(ge=0)
    profiles_count: int = Field(ge=0)
    requirements_count: int = Field(ge=0)
    llm_provider: str
