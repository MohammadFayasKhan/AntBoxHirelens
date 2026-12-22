"""Unified async LLM router supporting Gemini, Groq, Auto failover, and Mock fallback.

Routing rules:
- ``mode="mock"``: always uses the deterministic offline mock (zero API keys/tokens).
- ``mode="gemini"``: Gemini primary -> bounded retry -> optional secondary if
  ``auto`` semantics requested? No: explicit single-provider mode only falls back
  to the offline mock when ``offline_fallback=True``, preserving truthful failure
  reporting when failover is disabled.
- ``mode="groq"``: Groq primary -> bounded retry -> optional offline mock fallback.
- ``mode="auto"``: ``primary`` -> bounded retry -> ``secondary`` -> bounded retry
  -> optional deterministic offline mock fallback.

Every returned ``LLMCallResult`` truthfully records ``provider_used``, ``is_fallback``,
``used_offline_mock``, and ``fallback_reason`` so logs and UIs never misattribute
a fallback output to a live model.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import time
from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel

from app.config import Settings
from app.services.llm.base import BaseAsyncLLMProvider, sanitize_error_message
from app.services.llm.exceptions import (
    LLMAllProvidersFailedError,
    LLMConfigurationError,
    LLMError,
)
from app.services.llm.gemini_provider import GeminiAsyncProvider
from app.services.llm.groq_provider import GroqAsyncProvider
from app.services.llm.mock_provider import MockAsyncProvider
from app.services.llm.retry import retry_async
from app.services.llm.schemas import (
    LLMAttemptRecord,
    LLMCallResult,
    LLMRequest,
    ProviderHealthStatus,
    ProviderMode,
    ProviderName,
    ProviderTelemetryRecord,
)
from app.services.llm.telemetry import TelemetryRecorder, make_telemetry_event_id

T = TypeVar("T", bound=BaseModel)


class LLMRouter:
    """Single orchestration layer over Gemini, Groq, and deterministic Mock providers."""

    def __init__(
        self,
        *,
        mode: ProviderMode = "mock",
        primary: ProviderName = "gemini",
        secondary: str = "groq",
        offline_fallback: bool = True,
        max_retries: int = 2,
        gemini_provider: BaseAsyncLLMProvider | None = None,
        groq_provider: BaseAsyncLLMProvider | None = None,
        mock_provider: BaseAsyncLLMProvider | None = None,
        telemetry: TelemetryRecorder | None = None,
        retry_base_delay_seconds: float = 0.25,
    ) -> None:
        self.mode = mode
        self.primary: ProviderName = primary if primary in ("gemini", "groq") else "gemini"
        self.secondary = secondary if secondary in ("gemini", "groq", "none") else "none"
        self.offline_fallback = offline_fallback
        self.max_retries = max(0, int(max_retries))
        self._retry_base_delay = retry_base_delay_seconds
        self._providers: dict[ProviderName, BaseAsyncLLMProvider] = {
            "gemini": gemini_provider or GeminiAsyncProvider(api_key=None),
            "groq": groq_provider or GroqAsyncProvider(api_key=None),
            "mock": mock_provider or MockAsyncProvider(),
        }
        self.telemetry = telemetry or TelemetryRecorder()

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        fallback_factory: Callable[[LLMRequest, type[BaseModel]], BaseModel] | None = None,
        telemetry: TelemetryRecorder | None = None,
    ) -> LLMRouter:
        """Construct a configured ``LLMRouter`` from application ``Settings``."""
        gemini = GeminiAsyncProvider(
            api_key=settings.gemini_api_key,
            model_name=settings.gemini_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
        groq = GroqAsyncProvider(
            api_key=settings.groq_api_key,
            model_name=settings.groq_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
        mock = MockAsyncProvider(fallback_factory=fallback_factory)
        rec = telemetry or TelemetryRecorder(db_path=settings.resolved_db_path())
        return cls(
            mode=settings.llm_provider_mode,
            primary=settings.llm_primary_provider,
            secondary=settings.llm_secondary_provider,
            offline_fallback=settings.llm_offline_fallback,
            max_retries=settings.llm_max_retries,
            gemini_provider=gemini,
            groq_provider=groq,
            mock_provider=mock,
            telemetry=rec,
        )

    def _ordered_live_chain(self) -> list[ProviderName]:
        if self.mode == "mock":
            return []
        if self.mode == "gemini":
            return ["gemini"]
        if self.mode == "groq":
            return ["groq"]
        # mode == "auto"
        chain: list[ProviderName] = [self.primary]
        if self.secondary in ("gemini", "groq") and self.secondary != self.primary:
            chain.append(self.secondary)  # type: ignore[arg-type]
        return chain

    def get_provider_status(self) -> dict[str, object]:
        """Return non-secret configuration and readiness metadata for all providers."""
        statuses = [
            self._providers["gemini"].health_status(),
            self._providers["groq"].health_status(),
            self._providers["mock"].health_status(),
        ]
        return {
            "mode": self.mode,
            "primary_provider": self.primary,
            "secondary_provider": self.secondary,
            "offline_fallback": self.offline_fallback,
            "max_retries": self.max_retries,
            "providers": [s.model_dump(mode="json") for s in statuses],
        }

    def get_provider_health_models(self) -> list[ProviderHealthStatus]:
        """Return typed ``ProviderHealthStatus`` entries (never contains API keys)."""
        return [
            self._providers["gemini"].health_status(),
            self._providers["groq"].health_status(),
            self._providers["mock"].health_status(),
        ]

    async def generate_structured(
        self,
        request: LLMRequest,
        response_model: type[T],
    ) -> LLMCallResult[T]:
        """Execute a structured request across the configured provider chain."""
        overall_start = time.perf_counter()
        attempts: list[LLMAttemptRecord] = []
        chain = self._ordered_live_chain()
        primary_label: ProviderName = chain[0] if chain else "mock"
        last_error: LLMError | None = None

        for idx, pname in enumerate(chain):
            provider = self._providers[pname]
            is_secondary = idx > 0
            if not provider.is_configured():
                err = LLMConfigurationError(
                    f"{pname} provider is not configured (missing API key).",
                    provider=pname,
                )
                last_error = err
                attempts.append(
                    LLMAttemptRecord(
                        provider=pname,
                        model_name=provider.model_name,
                        attempt_number=1,
                        success=False,
                        latency_ms=0.0,
                        error_category=err.category,
                        error_message=sanitize_error_message(str(err)),
                    )
                )
                continue

            async def _invoke(
                attempt_num: int,
                _provider: BaseAsyncLLMProvider = provider,
                _pname: ProviderName = pname,
            ) -> tuple[T, object]:
                t0 = time.perf_counter()
                try:
                    out = await _provider.generate_structured(request, response_model)
                    attempts.append(
                        LLMAttemptRecord(
                            provider=_pname,
                            model_name=_provider.model_name,
                            attempt_number=attempt_num,
                            success=True,
                            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        )
                    )
                    return out
                except LLMError as exc:
                    attempts.append(
                        LLMAttemptRecord(
                            provider=_pname,
                            model_name=_provider.model_name,
                            attempt_number=attempt_num,
                            success=False,
                            latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                            error_category=exc.category,
                            error_message=sanitize_error_message(str(exc)),
                        )
                    )
                    raise

            try:
                data, usage = await retry_async(
                    _invoke,
                    max_retries=self.max_retries,
                    base_delay_seconds=self._retry_base_delay,
                )
                total_ms = round((time.perf_counter() - overall_start) * 1000.0, 3)
                fallback_reason = (
                    f"primary_failed:{last_error.category}"
                    if (is_secondary and last_error is not None)
                    else None
                )
                self.telemetry.record(
                    ProviderTelemetryRecord(
                        event_id=make_telemetry_event_id(),
                        correlation_id=request.correlation_id,
                        task=request.task,
                        provider_mode=self.mode,
                        provider_used=pname,
                        model_used=provider.model_name,
                        is_fallback=is_secondary,
                        fallback_reason=fallback_reason,
                        error_category=last_error.category if is_secondary and last_error else None,
                        error_message=(
                            sanitize_error_message(str(last_error))
                            if is_secondary and last_error
                            else None
                        ),
                        prompt_tokens=usage.prompt_tokens,  # type: ignore[attr-defined]
                        completion_tokens=usage.completion_tokens,  # type: ignore[attr-defined]
                        total_tokens=usage.total_tokens,  # type: ignore[attr-defined]
                        estimated_cost_usd=usage.estimated_cost_usd,  # type: ignore[attr-defined]
                        latency_ms=total_ms,
                        attempts_count=len(attempts),
                        status="fallback_success" if is_secondary else "success",
                    )
                )
                return LLMCallResult(
                    data=data,
                    provider_used=pname,
                    model_used=provider.model_name,
                    primary_provider=primary_label,
                    is_fallback=is_secondary,
                    used_offline_mock=False,
                    fallback_reason=fallback_reason,
                    usage=usage,  # type: ignore[arg-type]
                    latency_ms=total_ms,
                    attempts=attempts,
                )
            except LLMError as exc:
                last_error = exc
                continue

        # Offline mock path: either intentionally selected (mode="mock") or fallback.
        if self.mode == "mock" or self.offline_fallback:
            mock = self._providers["mock"]
            t0 = time.perf_counter()
            data, usage = await mock.generate_structured(request, response_model)
            mock_ms = round((time.perf_counter() - t0) * 1000.0, 3)
            total_ms = round((time.perf_counter() - overall_start) * 1000.0, 3)
            is_fb = self.mode != "mock"
            fb_reason = (
                f"all_live_providers_failed:{last_error.category}"
                if (is_fb and last_error is not None)
                else ("offline_fallback_used" if is_fb else None)
            )
            attempts.append(
                LLMAttemptRecord(
                    provider="mock",
                    model_name=mock.model_name,
                    attempt_number=1,
                    success=True,
                    latency_ms=mock_ms,
                )
            )
            self.telemetry.record(
                ProviderTelemetryRecord(
                    event_id=make_telemetry_event_id(),
                    correlation_id=request.correlation_id,
                    task=request.task,
                    provider_mode=self.mode,
                    provider_used="mock",
                    model_used=mock.model_name,
                    is_fallback=is_fb,
                    fallback_reason=fb_reason,
                    error_category=last_error.category if (is_fb and last_error) else None,
                    error_message=(
                        sanitize_error_message(str(last_error)) if (is_fb and last_error) else None
                    ),
                    prompt_tokens=0,
                    completion_tokens=0,
                    total_tokens=0,
                    estimated_cost_usd=0.0,
                    latency_ms=total_ms,
                    attempts_count=len(attempts),
                    status="fallback_success" if is_fb else "success",
                )
            )
            return LLMCallResult(
                data=data,
                provider_used="mock",
                model_used=mock.model_name,
                primary_provider=primary_label,
                is_fallback=is_fb,
                used_offline_mock=True,
                fallback_reason=fb_reason,
                usage=usage,
                latency_ms=total_ms,
                attempts=attempts,
            )

        total_ms = round((time.perf_counter() - overall_start) * 1000.0, 3)
        self.telemetry.record(
            ProviderTelemetryRecord(
                event_id=make_telemetry_event_id(),
                correlation_id=request.correlation_id,
                task=request.task,
                provider_mode=self.mode,
                provider_used=primary_label,
                model_used=self._providers[primary_label].model_name,
                is_fallback=False,
                fallback_reason=None,
                error_category=last_error.category if last_error else "provider_error",
                error_message=sanitize_error_message(str(last_error))
                if last_error
                else "All providers failed.",
                latency_ms=total_ms,
                attempts_count=max(1, len(attempts)),
                status="failed",
            )
        )
        raise LLMAllProvidersFailedError(
            f"All configured LLM providers failed: {sanitize_error_message(str(last_error))}",
            attempts=[a.model_dump(mode="json") for a in attempts],
        )

    def generate_structured_sync(
        self,
        request: LLMRequest,
        response_model: type[T],
    ) -> LLMCallResult[T]:
        """Run ``generate_structured`` safely from synchronous code or inside an event loop."""
        coro = self.generate_structured(request, response_model)
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, coro).result()
