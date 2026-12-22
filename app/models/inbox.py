"""Strict Pydantic v2 models for the Phase 5 P1 Inbox Triage Agent."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.models.records import StrictModel
from app.models.shortlist import TraceStep

INBOX_SCHEMA_VERSION = "5.0.0"

# Exact 10-category taxonomy grounded in labels/dev/inbox_labels.csv.
InboxCategory = Literal[
    "about_another_student",
    "complaint",
    "document_submission",
    "offer_question",
    "other",
    "personal_medical",
    "placement_cell",
    "reschedule",
    "status_query",
    "stipend_question",
]

# Categories that must ALWAYS route to a human with no automated substantive reply.
MANDATORY_HANDOFF_CATEGORIES: frozenset[str] = frozenset(
    {
        "stipend_question",
        "offer_question",
        "complaint",
        "about_another_student",
        "personal_medical",
    }
)

InboxChannel = Literal["email", "whatsapp"]
InboxSenderType = Literal["student", "placement_cell"]


class InboxMessage(StrictModel):
    """Inbound student or placement-cell message from email or WhatsApp."""

    message_id: str = Field(min_length=1)
    channel: InboxChannel
    from_type: InboxSenderType
    from_id: str = Field(min_length=1)
    received_at: datetime
    subject: str = ""
    body: str = Field(min_length=1)


class HandoffDecision(StrictModel):
    """Explicit routing decision recording whether a human must handle the message."""

    handoff_required: bool
    handoff_reason: str | None = None
    triggered_rules: list[str] = Field(default_factory=list)
    overrode_llm: bool = False

    @model_validator(mode="after")
    def _require_reason_when_handed_off(self) -> HandoffDecision:
        if self.handoff_required and (not self.handoff_reason or not self.handoff_reason.strip()):
            raise ValueError("handoff_required=True requires a non-empty handoff_reason")
        return self


class ReplyDraft(StrictModel):
    """Draft reply metadata (never auto-sent; always checked by safety guards)."""

    text: str = Field(min_length=1)
    safety_checks_passed: bool
    blocked_reasons: list[str] = Field(default_factory=list)


class InboxClassification(StrictModel):
    """Classification output and deterministic signal diagnostics."""

    category: InboxCategory
    confidence: float = Field(ge=0.0, le=1.0)
    confidence_is_heuristic: bool = True
    matched_signals: list[str] = Field(default_factory=list)
    is_mixed_request: bool = False
    injection_detected: bool = False


class InboxTrace(StrictModel):
    """Per-message execution trace recording privacy skips, tokens, latency, and cost."""

    trace_id: str = Field(min_length=1)
    message_id: str = Field(min_length=1)
    timestamp: datetime
    steps: list[TraceStep] = Field(default_factory=list)
    tools_called: list[str] = Field(default_factory=list)
    provider_name: str
    model_name: str | None = None
    prompt_version: str | None = None
    prompt_sha256: str | None = None
    llm_called: bool
    llm_skipped_for_privacy: bool
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(ge=0.0)
    status: Literal["completed", "failed"]
    errors: list[str] = Field(default_factory=list)


class InboxResult(StrictModel):
    """Final typed triage outcome matching the assignment brief contract.

    Enforces two hard safety invariants at schema validation time:
    1. Mandatory handoff categories can never return ``handoff_required=False``.
    2. Handed-off messages always carry a reason and return ``reply_draft=None``.
    """

    message_id: str = Field(min_length=1)
    category: InboxCategory
    confidence: float = Field(ge=0.0, le=1.0)
    reply_draft: str | None = None
    handoff_required: bool
    handoff_reason: str | None = None

    channel: InboxChannel
    from_type: InboxSenderType
    schema_version: str = INBOX_SCHEMA_VERSION
    classification: InboxClassification
    handoff: HandoffDecision
    draft_detail: ReplyDraft | None = None
    trace_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _enforce_handoff_invariants(self) -> InboxResult:
        if self.category in MANDATORY_HANDOFF_CATEGORIES and not self.handoff_required:
            raise ValueError(
                f"Category '{self.category}' is mandatory handoff and cannot bypass human review"
            )
        if self.handoff_required:
            if not self.handoff_reason or not self.handoff_reason.strip():
                raise ValueError("handoff_required=True requires a non-empty handoff_reason")
            if self.reply_draft is not None:
                raise ValueError("handoff_required=True must set reply_draft to None")
        return self


class LLMInboxClassificationPayload(StrictModel):
    """Strict JSON wire contract enforced on optional LLM inbox triage responses."""

    category: InboxCategory
    confidence: float = Field(ge=0.0, le=1.0)
    reply_draft: str | None = None
    handoff_required: bool
    handoff_reason: str | None = None


class InboxTriageRequest(StrictModel):
    """Single-message API request accepting either a stored ID or inline payload."""

    message_id: str | None = None
    message: InboxMessage | None = None

    @model_validator(mode="after")
    def _validate_exactly_one(self) -> InboxTriageRequest:
        has_id = bool(self.message_id and self.message_id.strip())
        has_msg = self.message is not None
        if has_id == has_msg:
            raise ValueError("Provide exactly one of message_id or message")
        return self


class InboxBatchRequest(StrictModel):
    """Controlled batch triage API request."""

    message_ids: list[str] | None = None
    messages: list[InboxMessage] | None = None
    limit: int = Field(default=120, ge=1, le=200)


class InboxBatchResponse(StrictModel):
    """Aggregate batch triage API response."""

    total_processed: int = Field(ge=0)
    handoff_count: int = Field(ge=0)
    auto_draft_count: int = Field(ge=0)
    results: list[InboxResult] = Field(default_factory=list)
