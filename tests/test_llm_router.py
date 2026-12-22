"""Offline unit tests for the unified async Gemini + Groq + Mock LLM router."""

from __future__ import annotations

import asyncio

import pytest
from pydantic import BaseModel

from app.services.llm.base import BaseAsyncLLMProvider, sanitize_error_message
from app.services.llm.exceptions import (
    LLMAllProvidersFailedError,
    LLMAuthError,
    LLMMalformedOutputError,
    LLMNetworkError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.services.llm.groq_provider import groq_supports_strict_json_schema
from app.services.llm.mock_provider import MockAsyncProvider
from app.services.llm.router import LLMRouter
from app.services.llm.schemas import LLMRequest, LLMUsage, ProviderHealthStatus, ProviderName
from app.services.llm.telemetry import TelemetryRecorder


class _SamplePayload(BaseModel):
    answer: str
    score: int


class _StubProvider(BaseAsyncLLMProvider):
    """Configurable test double emitting scripted errors or valid payloads."""

    def __init__(
        self,
        name: ProviderName,
        model_name: str,
        outcomes: list[object],
        *,
        configured: bool = True,
    ) -> None:
        self.provider_name = name
        self.model_name = model_name
        self._outcomes = list(outcomes)
        self._configured = configured
        self.calls = 0

    def is_configured(self) -> bool:
        return self._configured

    def health_status(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider=self.provider_name,
            configured=self._configured,
            available=self._configured,
            model_name=self.model_name,
            status="ready" if self._configured else "unconfigured",
            detail="stub",
        )

    async def generate_structured(self, request: LLMRequest, response_model: type[BaseModel]):
        del request, response_model
        self.calls += 1
        outcome = self._outcomes.pop(0) if len(self._outcomes) > 1 else self._outcomes[0]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _req() -> LLMRequest:
    return LLMRequest(
        task="smoke_test",
        system_prompt="Return JSON.",
        user_prompt="Hello synthetic.",
        pii_minimized=True,
    )


def _mock() -> MockAsyncProvider:
    return MockAsyncProvider(
        fallback_factory=lambda _r, _m: _SamplePayload(answer="mock", score=0)
    )


def test_retry_transient_timeout_then_succeeds() -> None:
    gem = _StubProvider(
        "gemini",
        "gemini-2.5-flash",
        [
            LLMTimeoutError("slow", provider="gemini"),
            (_SamplePayload(answer="gem", score=1), LLMUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15, estimated_cost_usd=0.00001)),
        ],
    )
    router = LLMRouter(
        mode="gemini",
        max_retries=2,
        retry_base_delay_seconds=0.0,
        gemini_provider=gem,
        mock_provider=_mock(),
        telemetry=TelemetryRecorder(),
    )
    result = asyncio.run(router.generate_structured(_req(), _SamplePayload))
    assert gem.calls == 2
    assert result.provider_used == "gemini"
    assert result.is_fallback is False
    assert result.used_offline_mock is False
    assert result.usage.total_tokens == 15


def test_auth_and_quota_errors_do_not_retry_and_fail_over_to_groq() -> None:
    for err in (
        LLMAuthError("bad key", provider="gemini"),
        LLMQuotaExhaustedError("quota hit", provider="gemini"),
    ):
        gem = _StubProvider("gemini", "gemini-2.5-flash", [err])
        grq = _StubProvider(
            "groq",
            "llama-3.3-70b-versatile",
            [(_SamplePayload(answer="groq", score=2), LLMUsage(prompt_tokens=8, completion_tokens=4, total_tokens=12, estimated_cost_usd=0.00001))],
        )
        router = LLMRouter(
            mode="auto",
            primary="gemini",
            secondary="groq",
            max_retries=3,
            retry_base_delay_seconds=0.0,
            gemini_provider=gem,
            groq_provider=grq,
            mock_provider=_mock(),
            telemetry=TelemetryRecorder(),
        )
        result = asyncio.run(router.generate_structured(_req(), _SamplePayload))
        assert gem.calls == 1  # non-retryable error skips pointless retries
        assert grq.calls == 1
        assert result.provider_used == "groq"
        assert result.is_fallback is True
        assert result.used_offline_mock is False
        assert result.fallback_reason == f"primary_failed:{err.category}"


def test_reverse_failover_groq_to_gemini_and_malformed_output() -> None:
    grq = _StubProvider("groq", "llama-3.3-70b-versatile", [LLMMalformedOutputError("bad json", provider="groq")])
    gem = _StubProvider(
        "gemini",
        "gemini-2.5-flash",
        [(_SamplePayload(answer="gem-rescue", score=3), LLMUsage(prompt_tokens=5, completion_tokens=5, total_tokens=10))],
    )
    router = LLMRouter(
        mode="auto",
        primary="groq",
        secondary="gemini",
        max_retries=2,
        retry_base_delay_seconds=0.0,
        gemini_provider=gem,
        groq_provider=grq,
        mock_provider=_mock(),
        telemetry=TelemetryRecorder(),
    )
    result = asyncio.run(router.generate_structured(_req(), _SamplePayload))
    assert grq.calls == 1
    assert gem.calls == 1
    assert result.provider_used == "gemini"
    assert result.is_fallback is True
    assert result.fallback_reason == "primary_failed:malformed_output"


def test_both_providers_down_falls_back_truthfully_or_raises() -> None:
    gem = _StubProvider("gemini", "gemini-2.5-flash", [LLMRateLimitError("429", provider="gemini")])
    grq = _StubProvider("groq", "llama-3.3-70b-versatile", [LLMNetworkError("down", provider="groq")])

    rec = TelemetryRecorder()
    router_fb = LLMRouter(
        mode="auto",
        primary="gemini",
        secondary="groq",
        offline_fallback=True,
        max_retries=0,
        retry_base_delay_seconds=0.0,
        gemini_provider=gem,
        groq_provider=grq,
        mock_provider=_mock(),
        telemetry=rec,
    )
    res = asyncio.run(router_fb.generate_structured(_req(), _SamplePayload))
    assert res.provider_used == "mock"
    assert res.is_fallback is True
    assert res.used_offline_mock is True
    assert res.usage.total_tokens == 0
    assert res.usage.estimated_cost_usd == 0.0
    assert rec.summary()["fallback_events"] == 1

    router_strict = LLMRouter(
        mode="auto",
        primary="gemini",
        secondary="groq",
        offline_fallback=False,
        max_retries=0,
        retry_base_delay_seconds=0.0,
        gemini_provider=gem,
        groq_provider=grq,
        mock_provider=_mock(),
        telemetry=rec,
    )
    with pytest.raises(LLMAllProvidersFailedError):
        asyncio.run(router_strict.generate_structured(_req(), _SamplePayload))


def test_groq_capability_check_and_secret_redaction() -> None:
    assert groq_supports_strict_json_schema("openai/gpt-oss-120b") is True
    assert groq_supports_strict_json_schema("llama-3.3-70b-versatile") is False
    sanitized = sanitize_error_message(
        "Failed with key AIzaSyFAKEKEY12345678901234567890 and gsk_FAKEGROQKEY123456789012345678"
    )
    assert "AIzaSyFAKEKEY" not in sanitized
    assert "gsk_FAKEGROQKEY" not in sanitized
    assert "[REDACTED_KEY]" in sanitized
