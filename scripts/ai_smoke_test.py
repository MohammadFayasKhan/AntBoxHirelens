"""Synthetic-only smoke test for Gemini, Groq, bidirectional failover, and Mock fallback.

Zero candidate data or PII is ever used here. The script runs five scenarios:
1. Gemini solo (live when ``GEMINI_API_KEY`` is configured).
2. Groq solo (live when ``GROQ_API_KEY`` is configured).
3. Gemini -> Groq failover (primary intentionally unavailable via stub).
4. Groq -> Gemini failover (primary intentionally unavailable via stub).
5. Both live providers failing -> truthful deterministic Mock fallback.
"""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.services.llm.base import BaseAsyncLLMProvider
from app.services.llm.exceptions import LLMNetworkError
from app.services.llm.gemini_provider import GeminiAsyncProvider
from app.services.llm.groq_provider import GroqAsyncProvider
from app.services.llm.mock_provider import MockAsyncProvider
from app.services.llm.router import LLMRouter
from app.services.llm.schemas import (
    LLMRequest,
    LLMUsage,
    ProviderHealthStatus,
    ProviderName,
)


class SmokeTestReply(BaseModel):
    """Tiny synthetic schema used purely to validate structured LLM decoding."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    echo: str = Field(min_length=1, max_length=60)
    sum_two_plus_two: int


class _AlwaysFailProvider(BaseAsyncLLMProvider):
    """Test double simulating a transient outage to exercise failover paths."""

    supports_strict_json_schema = True

    def __init__(self, name: ProviderName) -> None:
        self.provider_name = name
        self.model_name = f"simulated-down-{name}"

    def is_configured(self) -> bool:
        return True

    def health_status(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider=self.provider_name,
            configured=True,
            available=False,
            model_name=self.model_name,
            status="unavailable",
            detail="Simulated outage for failover smoke test.",
        )

    async def generate_structured(
        self,
        request: LLMRequest,
        response_model: type[BaseModel],
    ) -> tuple[BaseModel, LLMUsage]:
        del request, response_model
        raise LLMNetworkError(
            f"Simulated transient failure on {self.provider_name}.",
            provider=self.provider_name,
        )


def _mock_factory(request: LLMRequest, response_model: type[BaseModel]) -> BaseModel:
    del request, response_model
    return SmokeTestReply(status="ok", echo="offline-mock-fallback", sum_two_plus_two=4)


def _make_request() -> LLMRequest:
    return LLMRequest(
        task="smoke_test",
        system_prompt=(
            "You are a smoke-test responder. Return strictly valid JSON with "
            'status="ok", echo="antbox-smoke", and sum_two_plus_two=4.'
        ),
        user_prompt="Compute 2 + 2 and return the required JSON object.",
        temperature=0.0,
        max_output_tokens=512,
        pii_minimized=True,
    )


async def run_smoke_suite() -> dict[str, object]:
    settings = Settings()
    req = _make_request()
    gemini = GeminiAsyncProvider(
        api_key=settings.gemini_api_key,
        model_name=settings.gemini_model,
        timeout_seconds=min(settings.llm_timeout_seconds, 20.0),
    )
    groq = GroqAsyncProvider(
        api_key=settings.groq_api_key,
        model_name=settings.groq_model,
        timeout_seconds=min(settings.llm_timeout_seconds, 20.0),
    )
    mock = MockAsyncProvider(fallback_factory=_mock_factory)

    results: dict[str, object] = {}

    async def _run_case(label: str, router: LLMRouter) -> None:
        try:
            out = await router.generate_structured(req, SmokeTestReply)
            results[label] = {
                "ok": out.data.sum_two_plus_two == 4,
                "provider_used": out.provider_used,
                "model_used": out.model_used,
                "is_fallback": out.is_fallback,
                "used_offline_mock": out.used_offline_mock,
                "fallback_reason": out.fallback_reason,
                "tokens": out.usage.total_tokens,
                "estimated_cost_usd": out.usage.estimated_cost_usd,
                "latency_ms": out.latency_ms,
                "attempts": len(out.attempts),
            }
        except Exception as exc:
            results[label] = {
                "ok": False,
                "error_type": type(exc).__name__,
                "error": str(exc)[:300],
            }

    # 1. Gemini solo (no silent fallback so live errors surface truthfully)
    await _run_case(
        "gemini_solo",
        LLMRouter(
            mode="gemini",
            offline_fallback=False,
            max_retries=1,
            gemini_provider=gemini,
            groq_provider=groq,
            mock_provider=mock,
        ),
    )
    # 2. Groq solo (no silent fallback)
    await _run_case(
        "groq_solo",
        LLMRouter(
            mode="groq",
            offline_fallback=False,
            max_retries=1,
            gemini_provider=gemini,
            groq_provider=groq,
            mock_provider=mock,
        ),
    )
    # 3. Gemini down -> Groq failover
    await _run_case(
        "failover_gemini_to_groq",
        LLMRouter(
            mode="auto",
            primary="gemini",
            secondary="groq",
            offline_fallback=False,
            max_retries=0,
            gemini_provider=_AlwaysFailProvider("gemini"),
            groq_provider=groq,
            mock_provider=mock,
        ),
    )
    # 4. Groq down -> Gemini failover
    await _run_case(
        "failover_groq_to_gemini",
        LLMRouter(
            mode="auto",
            primary="groq",
            secondary="gemini",
            offline_fallback=False,
            max_retries=0,
            gemini_provider=gemini,
            groq_provider=_AlwaysFailProvider("groq"),
            mock_provider=mock,
        ),
    )
    # 5. Both live providers down -> truthful deterministic mock fallback
    await _run_case(
        "both_down_mock_fallback",
        LLMRouter(
            mode="auto",
            primary="gemini",
            secondary="groq",
            offline_fallback=True,
            max_retries=0,
            gemini_provider=_AlwaysFailProvider("gemini"),
            groq_provider=_AlwaysFailProvider("groq"),
            mock_provider=mock,
        ),
    )

    return results


def main() -> int:
    results = asyncio.run(run_smoke_suite())
    print(json.dumps(results, indent=2))
    # Mock fallback must always succeed; live tests depend on valid credentials.
    mock_ok = bool(results["both_down_mock_fallback"]["ok"])  # type: ignore[index]
    return 0 if mock_ok else 1


if __name__ == "__main__":
    sys.exit(main())
