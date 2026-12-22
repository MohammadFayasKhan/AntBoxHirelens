"""Deterministic offline mock provider conforming to ``BaseAsyncLLMProvider``."""

from __future__ import annotations

from collections.abc import Callable
from typing import TypeVar

from pydantic import BaseModel

from app.services.llm.base import BaseAsyncLLMProvider
from app.services.llm.exceptions import LLMConfigurationError
from app.services.llm.schemas import LLMRequest, LLMUsage, ProviderHealthStatus

T = TypeVar("T", bound=BaseModel)


class MockAsyncProvider(BaseAsyncLLMProvider):
    """Offline deterministic provider recording zero tokens and zero USD cost.

    Callers supply a task-specific ``fallback_factory`` so the mock produces valid
    structured data without ever pretending a live remote LLM responded.
    """

    provider_name = "mock"
    model_name = "deterministic-offline-v1"
    supports_strict_json_schema = True

    def __init__(
        self,
        fallback_factory: Callable[[LLMRequest, type[BaseModel]], BaseModel] | None = None,
    ) -> None:
        self._fallback_factory = fallback_factory

    def is_configured(self) -> bool:
        return True

    def health_status(self) -> ProviderHealthStatus:
        return ProviderHealthStatus(
            provider="mock",
            configured=True,
            available=True,
            model_name=self.model_name,
            supports_strict_json_schema=True,
            status="offline_fallback",
            detail="Deterministic offline provider ready (zero API keys, zero token cost).",
        )

    async def generate_structured(
        self,
        request: LLMRequest,
        response_model: type[T],
    ) -> tuple[T, LLMUsage]:
        if self._fallback_factory is None:
            raise LLMConfigurationError(
                f"MockAsyncProvider has no deterministic handler for {response_model.__name__}.",
                provider="mock",
            )
        produced = self._fallback_factory(request, response_model)
        validated = response_model.model_validate(produced)
        return validated, LLMUsage(
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            estimated_cost_usd=0.0,
            pricing_basis="deterministic_zero_cost",
        )
