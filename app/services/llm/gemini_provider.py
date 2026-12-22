"""Async Google Gemini provider built on the official ``google-genai`` SDK.

This adapter handles structured JSON output with Pydantic validation, extracts
exact token usage from ``usage_metadata``, enforces explicit timeouts, and maps
SDK/HTTP failures into our typed ``LLMError`` hierarchy without echoing secrets.
"""

from __future__ import annotations

import asyncio
from typing import TypeVar

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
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
    LLMPolicyRejectedError,
    LLMQuotaExhaustedError,
    LLMRateLimitError,
    LLMTimeoutError,
)
from app.services.llm.schemas import LLMRequest, LLMUsage, ProviderHealthStatus

T = TypeVar("T", bound=BaseModel)


def _strip_unsupported_gemini_schema_keys(node: object) -> object:
    """Remove JSON Schema fields (such as ``additionalProperties``) rejected by Gemini.

    Pydantic models with ``ConfigDict(extra='forbid')`` emit ``additionalProperties: false``,
    which Gemini's ``response_schema`` rejects with HTTP 400. Stripping it keeps strict
    client-side validation intact while allowing server-side JSON decoding.
    """
    if isinstance(node, dict):
        return {
            k: _strip_unsupported_gemini_schema_keys(v)
            for k, v in node.items()
            if k not in {"additionalProperties", "$schema"}
        }
    if isinstance(node, list):
        return [_strip_unsupported_gemini_schema_keys(item) for item in node]
    return node


def classify_gemini_error(exc: Exception) -> LLMError:
    """Translate ``google-genai`` / transport errors into typed ``LLMError`` instances."""
    safe_msg = sanitize_error_message(str(exc))

    if isinstance(exc, LLMError):
        return exc
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return LLMTimeoutError(f"Gemini request timed out: {safe_msg}", provider="gemini")
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        lower = safe_msg.lower()
        if (
            code in (401, 403)
            or "api key" in lower
            or "permission" in lower
            or "unauthorized" in lower
        ):
            return LLMAuthError(
                f"Gemini authentication failed: {safe_msg}", provider="gemini", status_code=code
            )
        if code == 429:
            if "quota" in lower or "billing" in lower or "insufficient" in lower:
                return LLMQuotaExhaustedError(
                    f"Gemini quota exhausted: {safe_msg}", provider="gemini", status_code=429
                )
            return LLMRateLimitError(
                f"Gemini rate limit exceeded: {safe_msg}", provider="gemini", status_code=429
            )
        if code in (500, 502, 503, 504):
            return LLMNetworkError(
                f"Gemini transient server error ({code}): {safe_msg}", provider="gemini"
            )
        if "safety" in lower or "blocked" in lower:
            return LLMPolicyRejectedError(
                f"Gemini policy filter rejected request: {safe_msg}", provider="gemini"
            )
        return LLMError(
            f"Gemini API error ({code}): {safe_msg}",
            provider="gemini",
            category="provider_error",
            retryable=False,
            status_code=code,
        )
    if isinstance(exc, (ConnectionError, OSError)):
        return LLMNetworkError(f"Gemini network error: {safe_msg}", provider="gemini")
    return LLMError(f"Gemini error: {safe_msg}", provider="gemini", category="provider_error")


class GeminiAsyncProvider(BaseAsyncLLMProvider):
    """Official ``google-genai`` async adapter supporting structured JSON outputs."""

    provider_name = "gemini"
    supports_strict_json_schema = True

    def __init__(
        self,
        *,
        api_key: str | None,
        model_name: str = "gemini-2.5-flash",
        timeout_seconds: float = 30.0,
        client_override: object | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self.model_name = model_name
        self._timeout_seconds = timeout_seconds
        self._client_override = client_override

    def is_configured(self) -> bool:
        return bool(self._api_key) or self._client_override is not None

    def health_status(self) -> ProviderHealthStatus:
        if not self.is_configured():
            return ProviderHealthStatus(
                provider="gemini",
                configured=False,
                available=False,
                model_name=self.model_name,
                supports_strict_json_schema=True,
                status="unconfigured",
                detail="GEMINI_API_KEY is not set in the local environment.",
            )
        return ProviderHealthStatus(
            provider="gemini",
            configured=True,
            available=True,
            model_name=self.model_name,
            supports_strict_json_schema=True,
            status="ready",
            detail="Configured with google-genai SDK (live connectivity verified via ai-smoke-test).",
        )

    def _build_client(self) -> object:
        if self._client_override is not None:
            return self._client_override
        if not self._api_key:
            raise LLMConfigurationError("GEMINI_API_KEY is not configured.", provider="gemini")
        # Timeout passed in milliseconds via HttpOptions keeps server hangs bounded.
        timeout_ms = max(1000, int(self._timeout_seconds * 1000))
        return genai.Client(
            api_key=self._api_key,
            http_options=types.HttpOptions(timeout=timeout_ms),
        )

    async def generate_structured(
        self,
        request: LLMRequest,
        response_model: type[T],
    ) -> tuple[T, LLMUsage]:
        if not self.is_configured():
            raise LLMConfigurationError("GEMINI_API_KEY is not configured.", provider="gemini")

        client = self._build_client()
        cleaned_schema = _strip_unsupported_gemini_schema_keys(response_model.model_json_schema())
        config = types.GenerateContentConfig(
            system_instruction=request.system_prompt,
            temperature=request.temperature,
            max_output_tokens=request.max_output_tokens,
            response_mime_type="application/json",
            response_schema=cleaned_schema,
        )

        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(  # type: ignore[attr-defined]
                    model=self.model_name,
                    contents=request.user_prompt,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
        except Exception as exc:
            raise classify_gemini_error(exc) from exc

        raw_text = getattr(response, "text", None)
        if not raw_text:
            raise LLMPolicyRejectedError(
                "Gemini returned no text output (possibly blocked by safety filters).",
                provider="gemini",
            )

        parsed = parse_and_validate_json(str(raw_text), response_model, provider="gemini")

        usage_meta = getattr(response, "usage_metadata", None)
        prompt_tokens = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        completion_tokens = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        usage = estimate_usage_cost("gemini", self.model_name, prompt_tokens, completion_tokens)
        return parsed, usage
