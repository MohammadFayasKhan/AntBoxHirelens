"""Async Groq provider built on the official ``groq`` Python SDK (``AsyncGroq``).

Not every model on Groq supports strict ``json_schema`` decoding, so we keep an
explicit capability check: supported models receive a strict JSON schema while
other models receive ``json_object`` mode plus schema instructions in the system
prompt. In both cases every response is independently validated with Pydantic.
"""

from __future__ import annotations

import asyncio
import json
from typing import TypeVar

import groq
import httpx
from pydantic import BaseModel

from app.services.llm.base import (
    BaseAsyncLLMProvider,
    parse_and_validate_json,
    sanitize_error_message,
)
from app.services.llm.cost_tracker import estimate_usage_cost
from app.services.llm.exceptions import (
    LLMAuthError,
    LLMConfigurationError,
    LLMError,
    LLMNetworkError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.services.llm.schemas import LLMRequest, LLMUsage, ProviderHealthStatus

T = TypeVar("T", bound=BaseModel)

# Groq models verified to support OpenAI-compatible strict json_schema responses.
# Other models (for example Llama 3.3 70B) safely fall back to json_object mode
# with full client-side Pydantic validation.
GROQ_STRICT_JSON_SCHEMA_MODELS = frozenset(
    {
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
        "moonshotai/kimi-k2-instruct",
    }
)


def groq_supports_strict_json_schema(model_name: str) -> bool:
    """Return True when ``model_name`` is known to support strict ``json_schema`` mode."""
    return model_name.strip().lower() in GROQ_STRICT_JSON_SCHEMA_MODELS


def classify_groq_error(exc: Exception) -> LLMError:
    """Translate Groq SDK / HTTP errors into our typed ``LLMError`` hierarchy."""
    safe_msg = sanitize_error_message(str(exc))

    if isinstance(exc, LLMError):
        return exc
    if isinstance(
        exc, (TimeoutError, asyncio.TimeoutError, groq.APITimeoutError, httpx.TimeoutException)
    ):
        return LLMTimeoutError(f"Groq request timed out: {safe_msg}", provider="groq")
    if isinstance(exc, (groq.AuthenticationError, groq.PermissionDeniedError)):
        return LLMAuthError(f"Groq authentication failed: {safe_msg}", provider="groq")
    if isinstance(exc, groq.RateLimitError):
        lower = safe_msg.lower()
        if "quota" in lower or "billing" in lower or "daily" in lower:
            return LLMQuotaExhaustedError(f"Groq quota exhausted: {safe_msg}", provider="groq")
        return LLMRateLimitError(f"Groq rate limit exceeded: {safe_msg}", provider="groq")
    if isinstance(exc, (groq.APIConnectionError, ConnectionError, OSError, httpx.NetworkError)):
        return LLMNetworkError(f"Groq network error: {safe_msg}", provider="groq")
    if isinstance(exc, groq.APIStatusError):
        code = getattr(exc, "status_code", None)
        if code in (500, 502, 503, 504):
            return LLMNetworkError(
                f"Groq transient server error ({code}): {safe_msg}", provider="groq"
            )
        return LLMError(
            f"Groq API error ({code}): {safe_msg}",
            provider="groq",
            category="provider_error",
            retryable=False,
            status_code=code,
        )
    return LLMError(f"Groq error: {safe_msg}", provider="groq", category="provider_error")


class GroqAsyncProvider(BaseAsyncLLMProvider):
    """Official ``groq.AsyncGroq`` adapter with capability-aware structured JSON output."""

    provider_name = "groq"

    def __init__(
        self,
        *,
        api_key: str | None,
        model_name: str = "openai/gpt-oss-120b",
        timeout_seconds: float = 30.0,
        client_override: object | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self.model_name = model_name
        self._timeout_seconds = timeout_seconds
        self._client_override = client_override
        self.supports_strict_json_schema = groq_supports_strict_json_schema(model_name)

    def is_configured(self) -> bool:
        return bool(self._api_key) or self._client_override is not None

    def health_status(self) -> ProviderHealthStatus:
        if not self.is_configured():
            return ProviderHealthStatus(
                provider="groq",
                configured=False,
                available=False,
                model_name=self.model_name,
                supports_strict_json_schema=self.supports_strict_json_schema,
                status="unconfigured",
                detail="GROQ_API_KEY is not set in the local environment.",
            )
        mode_note = (
            "strict json_schema"
            if self.supports_strict_json_schema
            else "json_object + Pydantic validation"
        )
        return ProviderHealthStatus(
            provider="groq",
            configured=True,
            available=True,
            model_name=self.model_name,
            supports_strict_json_schema=self.supports_strict_json_schema,
            status="ready",
            detail=f"Configured with AsyncGroq SDK ({mode_note}).",
        )

    def _build_client(self) -> object:
        if self._client_override is not None:
            return self._client_override
        if not self._api_key:
            raise LLMConfigurationError("GROQ_API_KEY is not configured.", provider="groq")
        # Disable internal SDK retries so LLMRouter owns retry budgets and telemetry.
        return groq.AsyncGroq(
            api_key=self._api_key,
            timeout=self._timeout_seconds,
            max_retries=0,
        )

    async def generate_structured(
        self,
        request: LLMRequest,
        response_model: type[T],
    ) -> tuple[T, LLMUsage]:
        if not self.is_configured():
            raise LLMConfigurationError("GROQ_API_KEY is not configured.", provider="groq")

        client = self._build_client()
        schema = response_model.model_json_schema()
        if self.supports_strict_json_schema:
            system_text = request.system_prompt
            response_format: dict[str, object] = {
                "type": "json_schema",
                "json_schema": {
                    "name": response_model.__name__,
                    "schema": schema,
                    "strict": False,
                },
            }
        else:
            schema_json = json.dumps(schema)
            system_text = (
                f"{request.system_prompt}\n\n"
                "Return ONLY valid JSON matching this JSON Schema (no markdown fences):\n"
                f"{schema_json}"
            )
            response_format = {"type": "json_object"}

        try:
            response = await asyncio.wait_for(
                client.chat.completions.create(  # type: ignore[attr-defined]
                    model=self.model_name,
                    messages=[
                        {"role": "system", "content": system_text},
                        {"role": "user", "content": request.user_prompt},
                    ],
                    temperature=request.temperature,
                    max_tokens=request.max_output_tokens,
                    response_format=response_format,
                ),
                timeout=self._timeout_seconds,
            )
        except Exception as exc:
            raise classify_groq_error(exc) from exc

        choices = getattr(response, "choices", None) or []
        raw_content = (
            getattr(getattr(choices[0], "message", None), "content", None) if choices else None
        )
        parsed = parse_and_validate_json(str(raw_content or ""), response_model, provider="groq")

        usage_obj = getattr(response, "usage", None)
        prompt_tokens = int(getattr(usage_obj, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage_obj, "completion_tokens", 0) or 0)
        usage = estimate_usage_cost("groq", self.model_name, prompt_tokens, completion_tokens)
        return parsed, usage
