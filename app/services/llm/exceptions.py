"""Typed exception hierarchy for unified Gemini, Groq, and Mock LLM routing.

Separating error categories lets the router decide accurately whether to retry,
fail over to the secondary provider, or surface a configuration error instead of
masking every problem behind a generic ``Exception``.
"""

from __future__ import annotations

from typing import Literal

LLMErrorCategory = Literal[
    "auth",
    "rate_limit",
    "quota_exhausted",
    "timeout",
    "network",
    "malformed_output",
    "policy_rejected",
    "configuration",
    "provider_error",
]


class LLMError(Exception):
    """Base error raised by any LLM provider adapter or router operation."""

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        category: LLMErrorCategory = "provider_error",
        retryable: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.provider = provider
        self.category = category
        self.retryable = retryable
        self.status_code = status_code


class LLMAuthError(LLMError):
    """Invalid, revoked, or unauthorized API key (non-retryable)."""

    def __init__(self, message: str, *, provider: str, status_code: int | None = 401) -> None:
        super().__init__(
            message,
            provider=provider,
            category="auth",
            retryable=False,
            status_code=status_code,
        )


class LLMRateLimitError(LLMError):
    """Transient HTTP 429 rate-limit error (eligible for bounded retry)."""

    def __init__(self, message: str, *, provider: str, status_code: int | None = 429) -> None:
        super().__init__(
            message,
            provider=provider,
            category="rate_limit",
            retryable=True,
            status_code=status_code,
        )


class LLMQuotaExhaustedError(LLMError):
    """Account/billing quota exhausted; retrying the same provider will not help."""

    def __init__(self, message: str, *, provider: str, status_code: int | None = 429) -> None:
        super().__init__(
            message,
            provider=provider,
            category="quota_exhausted",
            retryable=False,
            status_code=status_code,
        )


class LLMTimeoutError(LLMError):
    """Request exceeded the configured timeout budget (retryable once/twice)."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            category="timeout",
            retryable=True,
            status_code=None,
        )


class LLMNetworkError(LLMError):
    """Transient DNS, socket, or connection failure (retryable)."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            category="network",
            retryable=True,
            status_code=None,
        )


class LLMMalformedOutputError(LLMError):
    """Provider returned invalid JSON or output that violated the Pydantic schema."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            category="malformed_output",
            retryable=False,
            status_code=None,
        )


class LLMPolicyRejectedError(LLMError):
    """Local safety policy or provider content filter rejected the request/output."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            category="policy_rejected",
            retryable=False,
            status_code=None,
        )


class LLMConfigurationError(LLMError):
    """Missing API key, invalid model configuration, or unavailable provider setup."""

    def __init__(self, message: str, *, provider: str) -> None:
        super().__init__(
            message,
            provider=provider,
            category="configuration",
            retryable=False,
            status_code=None,
        )


class LLMAllProvidersFailedError(LLMError):
    """Raised when primary, secondary, and fallback options are all unavailable/disabled."""

    def __init__(self, message: str, *, attempts: list[dict[str, object]]) -> None:
        super().__init__(
            message,
            provider="router",
            category="provider_error",
            retryable=False,
            status_code=None,
        )
        self.attempts = attempts
