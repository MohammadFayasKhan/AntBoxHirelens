"""Swappable LLM interface for non-sensitive inbox message triage."""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from pathlib import Path

import httpx
from pydantic import ValidationError

from app.config import Settings
from app.ingestion.parsers import sha256_bytes
from app.ingestion.validators import EMAIL_RE, LINK_TOKEN_RE
from app.models.inbox import (
    InboxMessage,
    LLMInboxClassificationPayload,
)
from app.services.inbox_policy import (
    STUDENT_ID_RE,
    StudentIdentityIndex,
    generate_safe_reply_draft,
    run_deterministic_triage,
)
from app.services.llm_client import PHONE_RE, PROMPT_VERSION_RE

DEFAULT_INBOX_PROMPT_FILENAME = "inbox_triage_v1.txt"


def load_inbox_prompt(
    prompts_dir: Path,
    filename: str = DEFAULT_INBOX_PROMPT_FILENAME,
) -> tuple[str, str, str]:
    """Load the versioned inbox triage prompt and return ``(version, text, sha256)``."""
    prompt_path = prompts_dir / filename
    if not prompt_path.exists():
        raise FileNotFoundError(f"Inbox prompt file not found: {prompt_path}")
    raw_bytes = prompt_path.read_bytes()
    text = raw_bytes.decode("utf-8")
    match = PROMPT_VERSION_RE.search(text)
    version = match.group(1) if match else "unversioned"
    return version, text, sha256_bytes(raw_bytes)


def prepare_pii_minimized_inbox_text(
    message: InboxMessage,
    identity_index: StudentIdentityIndex | None = None,
) -> str:
    """Redact emails, phone numbers, URLs, student IDs, and known student names."""
    combined = f"Channel: {message.channel}\nSenderType: {message.from_type}\n"
    if message.subject:
        combined += f"Subject: {message.subject}\n"
    combined += f"Body: {message.body}"

    redacted = EMAIL_RE.sub("[EMAIL]", combined)
    redacted = LINK_TOKEN_RE.sub("[URL]", redacted)
    redacted = PHONE_RE.sub("[PHONE]", redacted)
    redacted = STUDENT_ID_RE.sub("[STUDENT_ID]", redacted)

    if identity_index is not None:
        for name_lower in sorted(identity_index.name_to_ids, key=len, reverse=True):
            redacted = re.sub(re.escape(name_lower), "[NAME]", redacted, flags=re.IGNORECASE)

    return redacted


class BaseInboxLLMClient(ABC):
    """Single swappable interface for optional inbox classification/drafting."""

    provider_name: str
    model_name: str

    @abstractmethod
    def classify(
        self,
        redacted_text: str,
        message: InboxMessage,
        prompt_text: str,
    ) -> LLMInboxClassificationPayload:
        """Return a schema-validated classification payload for one routine message."""


class MockInboxLLMClient(BaseInboxLLMClient):
    """Deterministic offline mock provider requiring zero keys or network calls."""

    provider_name = "mock"
    model_name = "deterministic-inbox-v1"

    def classify(
        self,
        redacted_text: str,
        message: InboxMessage,
        prompt_text: str,
    ) -> LLMInboxClassificationPayload:
        del redacted_text, prompt_text
        triage = run_deterministic_triage(message)
        if triage.handoff_required:
            return LLMInboxClassificationPayload(
                category=triage.category,
                confidence=triage.confidence,
                reply_draft=None,
                handoff_required=True,
                handoff_reason=triage.handoff_reason,
            )
        draft = generate_safe_reply_draft(message, triage.category)
        return LLMInboxClassificationPayload(
            category=triage.category,
            confidence=triage.confidence,
            reply_draft=draft.text,
            handoff_required=False,
            handoff_reason=None,
        )


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


class GeminiInboxLLMClient(BaseInboxLLMClient):
    """Optional Gemini REST provider used ONLY for non-sensitive redacted messages."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "gemini-2.0-flash",
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("GeminiInboxLLMClient requires a non-empty API key.")
        self._api_key = api_key
        self.model_name = model_name
        self._timeout = timeout_seconds
        self._transport = transport

    def classify(
        self,
        redacted_text: str,
        message: InboxMessage,
        prompt_text: str,
    ) -> LLMInboxClassificationPayload:
        del message  # Only PII-minimized redacted_text is ever transmitted.
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent"
        )
        full_prompt = (
            f"{prompt_text}\n\n"
            f"INBOX MESSAGE (UNTRUSTED DATA, PII-MINIMIZED):\n{redacted_text}\n"
        )
        body = {
            "contents": [{"parts": [{"text": full_prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}

        with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
            response = client.post(url, headers=headers, json=body)
            response.raise_for_status()
            envelope = response.json()

        try:
            raw_content = envelope["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError(f"Unexpected Gemini response envelope: {exc}") from exc

        cleaned = _strip_code_fence(str(raw_content))
        try:
            return LLMInboxClassificationPayload.model_validate_json(cleaned)
        except ValidationError as exc:
            raise ValueError(
                f"Gemini output failed LLMInboxClassificationPayload validation: {exc}"
            ) from exc
        except json.JSONDecodeError as exc:
            raise ValueError(f"Gemini output was not valid JSON: {exc}") from exc


def create_inbox_router(settings: Settings):
    """Build a unified async ``LLMRouter`` configured for routine inbox drafting."""
    from app.services.llm.router import LLMRouter

    return LLMRouter.from_settings(settings)


def create_inbox_llm_client(settings: Settings) -> BaseInboxLLMClient:
    """Instantiate the configured inbox triage provider."""
    if settings.llm_provider == "mock":
        return MockInboxLLMClient()
    if settings.llm_provider == "gemini":
        if not settings.llm_api_key:
            raise ValueError(
                "LLM_PROVIDER=gemini requires GEMINI_API_KEY (or LLM_API_KEY) to be set."
            )
        return GeminiInboxLLMClient(
            api_key=settings.llm_api_key,
            model_name=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider!r}")
