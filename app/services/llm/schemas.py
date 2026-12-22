"""Shared Pydantic v2 schemas for unified LLM requests, usage, health, and telemetry."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.services.llm.exceptions import LLMErrorCategory

ProviderMode = Literal["gemini", "groq", "auto", "mock"]
ProviderName = Literal["gemini", "groq", "mock"]
SecondaryProviderOption = Literal["gemini", "groq", "none"]
LLMTaskName = Literal[
    "resume_extraction",
    "requirement_interpretation",
    "inbox_drafting",
    "smoke_test",
    "assistant_conversation",
]


class LLMUsage(BaseModel):
    """Exact token counts reported by a provider (zero for deterministic mock runs)."""

    model_config = ConfigDict(extra="forbid")

    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    pricing_basis: str = "deterministic_zero_cost"


class LLMRequest(BaseModel):
    """Structured prompt bundle passed into every async LLM provider adapter.

    Callers are responsible for PII minimization before constructing ``user_prompt``.
    No raw candidate resumes or sensitive inbox bodies may be attached here.
    """

    model_config = ConfigDict(extra="forbid")

    task: LLMTaskName
    system_prompt: str
    user_prompt: str
    temperature: float = Field(default=0.0, ge=0.0, le=1.0)
    max_output_tokens: int = Field(default=2048, ge=1, le=8192)
    correlation_id: str | None = None
    pii_minimized: bool = True


class LLMAttemptRecord(BaseModel):
    """Audit record of a single provider attempt inside the router."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    model_name: str
    attempt_number: int = Field(ge=1)
    success: bool
    latency_ms: float = Field(ge=0.0)
    error_category: LLMErrorCategory | None = None
    error_message: str | None = None


class LLMCallResult[T: BaseModel](BaseModel):
    """Validated result returned by ``LLMRouter.generate_structured``.

    ``is_fallback`` is set truthfully whenever the router had to fall back to the
    secondary provider or the deterministic offline mock so callers and UIs never
    claim a live model produced a fallback output.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    data: T
    provider_used: ProviderName
    model_used: str
    primary_provider: ProviderName
    is_fallback: bool = False
    used_offline_mock: bool = False
    fallback_reason: str | None = None
    usage: LLMUsage = Field(default_factory=LLMUsage)
    latency_ms: float = Field(default=0.0, ge=0.0)
    attempts: list[LLMAttemptRecord] = Field(default_factory=list)


class ProviderHealthStatus(BaseModel):
    """Non-secret configuration and health snapshot for a single provider."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName
    configured: bool
    available: bool
    model_name: str
    supports_strict_json_schema: bool = False
    status: Literal["ready", "unconfigured", "unavailable", "offline_fallback"]
    detail: str


class ProviderTelemetryRecord(BaseModel):
    """Zero-PII, zero-secret telemetry row stored for observability and AI Control Center."""

    model_config = ConfigDict(extra="forbid")

    event_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    correlation_id: str | None = None
    task: LLMTaskName
    provider_mode: ProviderMode
    provider_used: ProviderName
    model_used: str
    is_fallback: bool = False
    fallback_reason: str | None = None
    error_category: LLMErrorCategory | None = None
    error_message: str | None = None
    prompt_tokens: int = Field(default=0, ge=0)
    completion_tokens: int = Field(default=0, ge=0)
    total_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0.0)
    latency_ms: float = Field(default=0.0, ge=0.0)
    attempts_count: int = Field(default=1, ge=1)
    status: Literal["success", "fallback_success", "failed"]
