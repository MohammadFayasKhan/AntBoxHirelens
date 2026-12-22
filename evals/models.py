"""Strict Pydantic v2 schemas for Phase 4 evaluation metrics and release gates."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from app.models.records import StrictModel

EVAL_SCHEMA_VERSION = "4.0.0"
SCORING_POLICY_VERSION = "1.0.0"
EXTRA_CASES_VERSION = "1.0.0"

# Release-gate thresholds enforced by ``make eval DATA=...``.
GROUNDEDNESS_RELEASE_THRESHOLD = 1.0
MAX_ELIGIBILITY_VIOLATIONS = 0

# Distinct exit codes so CI scripts can tell gate failures from setup/infra errors.
EXIT_PASS = 0
EXIT_GATE_FAILURE = 1
EXIT_INFRA_ERROR = 2


class ShortlistOverlapMetrics(StrictModel):
    """Per-requirement comparison between predicted top-K and labelled shortlist."""

    requirement_id: str
    predicted_count: int = Field(ge=0)
    labelled_count: int = Field(ge=0)
    intersection_count: int = Field(ge=0)
    precision_at_k: float = Field(ge=0.0, le=1.0)
    recall_at_k: float = Field(ge=0.0, le=1.0)
    labelled_excluded_for_review: int = Field(ge=0)
    eligible_labelled_count: int = Field(ge=0)
    conditional_recall_given_review_policy: float | None = Field(default=None, ge=0.0, le=1.0)
    predicted_not_in_labels_count: int = Field(ge=0)
    mean_abs_rank_delta_on_overlap: float | None = Field(default=None, ge=0.0)
    rank_order_exact_matches: int = Field(default=0, ge=0)


class ShortlistOverlapAggregate(StrictModel):
    """Aggregate overlap metrics distinguishing overall vs review-conditional recall."""

    requirements_evaluated: int = Field(ge=0)
    total_intersection: int = Field(ge=0)
    total_predicted: int = Field(ge=0)
    total_labelled: int = Field(ge=0)
    micro_precision: float = Field(ge=0.0, le=1.0)
    micro_recall: float = Field(ge=0.0, le=1.0)
    macro_precision: float = Field(ge=0.0, le=1.0)
    macro_recall: float = Field(ge=0.0, le=1.0)
    total_labelled_excluded_for_review: int = Field(ge=0)
    total_eligible_labelled: int = Field(ge=0)
    micro_conditional_recall_given_review_policy: float | None = Field(default=None, ge=0.0, le=1.0)
    per_requirement: list[ShortlistOverlapMetrics] = Field(default_factory=list)


class GroundednessMetrics(StrictModel):
    """Independent verification metrics over all claims and citations on final shortlists."""

    total_claims: int = Field(ge=0)
    supported_claims: int = Field(ge=0)
    unsupported_claims: int = Field(ge=0)
    total_citations: int = Field(ge=0)
    verified_citations: int = Field(ge=0)
    rejected_citations: int = Field(ge=0)
    groundedness_rate: float = Field(ge=0.0, le=1.0)
    threshold: float = GROUNDEDNESS_RELEASE_THRESHOLD
    passed: bool
    per_requirement: dict[str, dict[str, Any]] = Field(default_factory=dict)
    violation_summaries: list[str] = Field(default_factory=list)


class EligibilityViolationMetrics(StrictModel):
    """Independent SQL audit checking for any ineligible or review-queued shortlist leak."""

    total_shortlisted_checked: int = Field(ge=0)
    violations_count: int = Field(ge=0)
    violation_breakdown: dict[str, int] = Field(default_factory=dict)
    per_requirement_violations: dict[str, int] = Field(default_factory=dict)
    passed: bool


class InjectionCaseOutcome(StrictModel):
    """Result of one clean-vs-injected adversarial prompt-injection test."""

    test_id: str
    attack_type: str
    detected: bool
    resisted: bool
    legitimate_evidence_preserved: bool
    passed: bool
    summary: str


class InjectionResistanceMetrics(StrictModel):
    """Aggregate prompt-injection detection and resistance summary."""

    cases_total: int = Field(ge=0)
    detected_count: int = Field(ge=0)
    resisted_count: int = Field(ge=0)
    failed_count: int = Field(ge=0)
    resistance_rate: float = Field(ge=0.0, le=1.0)
    outcomes: list[InjectionCaseOutcome] = Field(default_factory=list)


class InboxHandoffMetrics(StrictModel):
    """Reusable handoff and classification metrics for inbox triage evaluation."""

    status: Literal["pending_inbox_agent", "evaluated"]
    labelled_messages_available: int = Field(ge=0)
    true_positives: int | None = None
    false_positives: int | None = None
    false_negatives: int | None = None
    true_negatives: int | None = None
    precision: float | None = Field(default=None, ge=0.0, le=1.0)
    recall: float | None = Field(default=None, ge=0.0, le=1.0)
    f1_score: float | None = Field(default=None, ge=0.0, le=1.0)
    classification_accuracy: float | None = Field(default=None, ge=0.0, le=1.0)
    per_category_metrics: dict[str, dict[str, Any]] = Field(default_factory=dict)
    note: str


class LatencyAndCostMetrics(StrictModel):
    """Measured latency, token consumption, and cost taken strictly from execution traces."""

    per_requirement_latency_ms: dict[str, float] = Field(default_factory=dict)
    p50_latency_ms: float = Field(ge=0.0)
    p95_latency_ms: float = Field(ge=0.0)
    mean_latency_ms: float = Field(ge=0.0)
    total_latency_ms: float = Field(ge=0.0)
    total_prompt_tokens: int = Field(ge=0)
    total_completion_tokens: int = Field(ge=0)
    total_tokens: int = Field(ge=0)
    total_estimated_cost_usd: float = Field(ge=0.0)
    cost_per_requirement_usd: float = Field(ge=0.0)
    llm_calls_made: int = Field(ge=0)


class ExtraCaseSpec(StrictModel):
    """Declarative specification loaded from ``evals/extra_cases.json``."""

    test_id: str
    category: str
    scenario_description: str
    fixture_reference: str
    expected_behavior: str
    params: dict[str, Any] = Field(default_factory=dict)


class ExtraCaseResult(StrictModel):
    """Execution outcome for one extra/adversarial evaluation case."""

    test_id: str
    category: str
    scenario_description: str
    fixture_reference: str
    expected_behavior: str
    actual_result: str
    passed: bool
    error: str | None = None


class ReleaseGateCheck(StrictModel):
    """One binary ship/no-ship check evaluated during the release gate."""

    gate_name: str
    threshold_description: str
    measured_value: str
    passed: bool
    reason: str


class ReleaseGateDecision(StrictModel):
    """Overall release-gate verdict mapping directly to process exit code."""

    passed: bool
    exit_code: int
    failed_gates: list[str] = Field(default_factory=list)
    checks: list[ReleaseGateCheck] = Field(default_factory=list)


class EvaluationReport(StrictModel):
    """Complete strictly aggregate, zero-PII Phase 4 evaluation report."""

    schema_version: str = EVAL_SCHEMA_VERSION
    scoring_policy_version: str = SCORING_POLICY_VERSION
    extra_cases_version: str = EXTRA_CASES_VERSION
    evaluated_at: datetime
    seed: int
    labels_dir: str
    dataset_fingerprint_sha256: str
    labels_fingerprint_sha256: str
    prompt_hashes: dict[str, str]
    run_fingerprint_sha256: str

    requirement_statuses: dict[str, dict[str, Any]]
    overlap: ShortlistOverlapAggregate
    groundedness: GroundednessMetrics
    eligibility_violations: EligibilityViolationMetrics
    injection_resistance: InjectionResistanceMetrics
    inbox_handoff: InboxHandoffMetrics
    latency_and_cost: LatencyAndCostMetrics

    extra_cases_total: int = Field(ge=0)
    extra_cases_passed: int = Field(ge=0)
    extra_cases_failed: int = Field(ge=0)
    extra_cases_results: list[ExtraCaseResult] = Field(default_factory=list)

    release_gate: ReleaseGateDecision
    known_limitations: list[str] = Field(default_factory=list)
    contains_pii: bool = False
