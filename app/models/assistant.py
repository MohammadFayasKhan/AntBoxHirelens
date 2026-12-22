"""Typed contracts for the conversational AntBox Assistant (``/api/v1/assistant``)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AssistantIntent = Literal[
    "greeting",
    "help",
    "recruitment_overview",
    "pending_reviews",
    "generate_shortlist",
    "shortlist_list",
    "excluded_candidates",
    "requirements_list",
    "explain_candidate",
    "candidate_profile",
    "compare_candidates",
    "cgpa_discrepancy",
    "requirement_info",
    "extract_requirement",
    "inbox_handoffs",
    "classify_inbox_message",
    "evaluation_results",
    "release_gate_status",
    "provider_health",
    "record_review_decision",
    "refused",
    "general",
]

ConfirmableTool = Literal["generate_shortlist", "record_review_decision"]


class PendingAction(BaseModel):
    """A consequential action the assistant will only run after explicit confirmation."""

    model_config = ConfigDict(extra="forbid")

    tool: ConfirmableTool
    arguments: dict[str, Any] = Field(default_factory=dict)
    description: str


class AssistantChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(default="", max_length=6000)
    requirement_id: str | None = Field(default=None, max_length=64)
    candidate_id: str | None = Field(default=None, max_length=32)
    confirm_action: PendingAction | None = None


class AssistantEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    quote: str | None = None
    source: str | None = None
    verified: bool | None = None


class AssistantSections(BaseModel):
    """Mandatory Result / Why / Evidence / Rule / Next action structure."""

    model_config = ConfigDict(extra="forbid")

    result: str
    why: str
    evidence: list[AssistantEvidence] = Field(default_factory=list)
    rule: str
    next_action: str
    confidence: str | None = None


class AssistantToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str
    status: Literal["ok", "denied", "error", "not_found"]
    latency_ms: float
    input_refs: dict[str, Any] = Field(default_factory=dict)
    summary: str = ""


class AssistantChatResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: str
    intent: AssistantIntent
    text: str | None = None
    sections: AssistantSections | None = None
    pending_action: PendingAction | None = None
    data: dict[str, Any] | None = None
    tool_calls: list[AssistantToolCall] = Field(default_factory=list)
    provider_used: str = "deterministic"
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0
    safety_notes: list[str] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)


class AssistantLLMAnswer(BaseModel):
    """Schema the LLM must return for general conversational questions."""

    model_config = ConfigDict(extra="forbid")

    answer: str = Field(min_length=1, max_length=1500)
