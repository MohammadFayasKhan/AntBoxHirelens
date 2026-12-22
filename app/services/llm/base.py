"""Abstract base contract implemented by Gemini, Groq, and Mock async providers."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from app.services.llm.exceptions import LLMMalformedOutputError
from app.services.llm.schemas import LLMRequest, LLMUsage, ProviderHealthStatus, ProviderName

T = TypeVar("T", bound=BaseModel)


def strip_markdown_code_fence(text: str) -> str:
    """Strip optional ```json ... ``` wrappers some models emit around JSON."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def parse_and_validate_json[T: BaseModel](
    raw_text: str,
    response_model: type[T],
    *,
    provider: str,
) -> T:
    """Parse raw model text strictly into ``response_model`` or raise typed error."""
    cleaned = strip_markdown_code_fence(raw_text)
    if not cleaned:
        raise LLMMalformedOutputError(
            f"{provider} returned an empty response body.",
            provider=provider,
        )
    try:
        return response_model.model_validate_json(cleaned)
    except ValidationError as exc:
        raise LLMMalformedOutputError(
            f"{provider} output failed {response_model.__name__} validation: {exc}",
            provider=provider,
        ) from exc
    except json.JSONDecodeError as exc:
        raise LLMMalformedOutputError(
            f"{provider} output was not valid JSON: {exc}",
            provider=provider,
        ) from exc


def sanitize_error_message(message: str) -> str:
    """Prevent accidental API-key echoes from entering logs or telemetry rows."""
    cleaned = re.sub(r"AIza[0-9A-Za-z_\-]{20,}", "[REDACTED_KEY]", message)
    cleaned = re.sub(r"gsk_[0-9A-Za-z_\-]{20,}", "[REDACTED_KEY]", cleaned)
    cleaned = re.sub(r"Bearer\s+[0-9A-Za-z._\-]{16,}", "Bearer [REDACTED_TOKEN]", cleaned)
    return cleaned[:400]


class BaseAsyncLLMProvider(ABC):
    """Unified async interface implemented by every provider adapter."""

    provider_name: ProviderName
    model_name: str
    supports_strict_json_schema: bool = False

    @abstractmethod
    def is_configured(self) -> bool:
        """Return whether the provider has credentials/configuration to run."""

    @abstractmethod
    def health_status(self) -> ProviderHealthStatus:
        """Return a non-secret status snapshot for health endpoints and UIs."""

    @abstractmethod
    async def generate_structured(
        self,
        request: LLMRequest,
        response_model: type[T],
    ) -> tuple[T, LLMUsage]:
        """Generate a schema-validated ``response_model`` plus measured ``LLMUsage``."""
