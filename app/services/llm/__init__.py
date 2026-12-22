"""Unified asynchronous Gemini + Groq + Mock LLM engine package."""

from app.services.llm.base import BaseAsyncLLMProvider
from app.services.llm.cost_tracker import estimate_usage_cost
from app.services.llm.exceptions import (
    LLMAllProvidersFailedError,
    LLMAuthError,
    LLMConfigurationError,
    LLMError,
    LLMMalformedOutputError,
    LLMNetworkError,
    LLMPolicyRejectedError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.services.llm.gemini_provider import GeminiAsyncProvider
from app.services.llm.groq_provider import GroqAsyncProvider, groq_supports_strict_json_schema
from app.services.llm.mock_provider import MockAsyncProvider
from app.services.llm.router import LLMRouter
from app.services.llm.schemas import (
    LLMAttemptRecord,
    LLMCallResult,
    LLMRequest,
    LLMUsage,
    ProviderHealthStatus,
    ProviderMode,
    ProviderName,
    ProviderTelemetryRecord,
)
from app.services.llm.telemetry import TelemetryRecorder

__all__ = [
    "BaseAsyncLLMProvider",
    "GeminiAsyncProvider",
    "GroqAsyncProvider",
    "LLMAttemptRecord",
    "LLMAllProvidersFailedError",
    "LLMAuthError",
    "LLMCallResult",
    "LLMConfigurationError",
    "LLMError",
    "LLMMalformedOutputError",
    "LLMNetworkError",
    "LLMPolicyRejectedError",
    "LLMQuotaExhaustedError",
    "LLMRateLimitError",
    "LLMRequest",
    "LLMRouter",
    "LLMTimeoutError",
    "LLMUsage",
    "MockAsyncProvider",
    "ProviderHealthStatus",
    "ProviderMode",
    "ProviderName",
    "ProviderTelemetryRecord",
    "TelemetryRecorder",
    "estimate_usage_cost",
    "groq_supports_strict_json_schema",
]
