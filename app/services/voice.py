"""Dedicated Groq Cloud Voice Client & Service for AntBox Assistant.

Maintains strict credential isolation from the main LLM pipeline (identical to the
OneeLpuAgent voice architecture):
  - STT: Groq Whisper (``whisper-large-v3``) via ``GROQ_VOICE_API_KEY`` pool
         endpoint ``https://api.groq.com/openai/v1/audio/transcriptions``
  - TTS: Groq Orpheus (``canopylabs/orpheus-v1-english``, WAV) via ``GROQ_VOICE_API_KEY`` pool
         endpoint ``https://api.groq.com/openai/v1/audio/speech``
  - Main LLM uses ``GROQ_API_KEY`` / ``GEMINI_API_KEY`` through ``LLMRouter``.

Round-robin rotation spreads concurrent STT/TTS segments across the dedicated voice
credential pool (``GROQ_VOICE_API_KEY``, ``GROQ_VOICE_API_1``, ``GROQ_VOICE_API_2``)
with automatic failover on transient errors. Multi-sentence TTS responses are split
at 195-character boundaries, synthesized in parallel, and seamlessly spliced into a
single valid RIFF/WAVE payload.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import re
import struct
from typing import Any

import httpx
from pydantic import BaseModel, Field

from app.config import Settings

logger = logging.getLogger("antbox.voice.groq")

GROQ_AUDIO_TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_AUDIO_SPEECH_URL = "https://api.groq.com/openai/v1/audio/speech"

VALID_ORPHEUS_VOICES = frozenset({"autumn", "diana", "hannah", "austin", "daniel", "troy"})

# Domain vocabulary prompt for Whisper - words only (no candidate/req IDs that could
# prime repetition hallucinations over silence/noise).
STT_PROMPT = (
    "AntBox recruitment candidate shortlist requirement eligibility CGPA "
    "resume review queue inbox handoff evaluation release gate sprint score"
)

_ROTATION_COUNTER = itertools.count()


def next_key_rotation(total: int) -> int:
    """Return the next round-robin start slot across the voice credential pool."""
    if total <= 1:
        return 0
    return next(_ROTATION_COUNTER) % total


class VoiceTranscriptionJsonRequest(BaseModel):
    audio_base64: str = Field(..., description="Base64 encoded audio data")
    content_type: str | None = Field(default="audio/webm", description="MIME type of the audio")
    filename: str | None = Field(default="speech.webm", description="Audio filename")


class VoiceTranscriptionResponse(BaseModel):
    text: str = Field(..., description="Transcribed text from audio stream")
    language: str | None = Field(default="en", description="Detected language code")
    duration: float | None = Field(default=None, description="Audio duration in seconds if known")
    model: str = Field(default="whisper-large-v3", description="Groq Whisper model used")


class VoiceSynthesisRequest(BaseModel):
    text: str = Field(..., max_length=8000, description="Text to synthesize into speech")
    voice: str | None = Field(default="autumn", description="Groq Orpheus voice identifier")
    model: str | None = Field(default=None, description="Optional TTS model override")
    response_format: str | None = Field(default="wav", description="Audio format (wav for Orpheus)")
    naturalize: bool = Field(
        default=True,
        description="Rewrite verbose chat output into a concise, natural spoken summary before TTS",
    )
    user_query: str | None = Field(
        default=None,
        max_length=500,
        description="Optional original user question for natural conversational framing",
    )


class VoiceHealthResponse(BaseModel):
    status: str = Field(..., description="Service health: ok or degraded")
    stt_provider: str = Field(default="groq-whisper-large-v3")
    tts_provider: str = Field(default="groq-canopylabs/orpheus-v1-english")
    has_voice_key: bool = Field(..., description="Whether at least one voice key is configured")
    voice_key_count: int = Field(default=0, description="Count of round-robin voice keys configured")


def transform_speech_text(text: str) -> str:
    """Clean markdown, tables, code blocks, and symbols for natural Orpheus speech."""
    if not text:
        return text
    out = text
    out = re.sub(r"```[\s\S]*?```", "", out)
    out = re.sub(r"`([^`]+)`", r"\1", out)
    out = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", out)
    out = re.sub(r"^\s*\|?[\s:-]+\|.*$\n?", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*\|.*\n?", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*>\s*", "", out, flags=re.MULTILINE)
    out = re.sub(r"^\s*[-*•]\s+", "", out, flags=re.MULTILINE)
    out = re.sub(r"[*~]+", "", out)
    out = re.sub(r"_+", " ", out)
    out = re.sub(r"^#+\s+.*$", "", out, flags=re.MULTILINE)
    out = re.sub(r"\|", ", ", out)
    out = re.sub(r",\s*,+", ", ", out)
    out = re.sub(r"\s+", " ", out).strip()
    out = re.sub(r"(?<![\d/])(\d{1,3})\s*/\s*(\d{1,3})(?![\d/])", r"\1 out of \2", out)
    out = re.sub(r"\bCGPA\b", "C G P A", out)
    return out


def _split_into_orpheus_segments(text: str, max_chars: int = 195) -> list[str]:
    """Split text into sentence/clause segments fitting Groq Orpheus's character limit."""
    cleaned = re.sub(r"\s+", " ", text.strip())
    if not cleaned:
        return []
    if len(cleaned) <= max_chars:
        return [cleaned]

    raw_parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", cleaned) if p.strip()]
    if not raw_parts:
        raw_parts = [cleaned]

    segments: list[str] = []
    current_segment = ""

    for part in raw_parts:
        if not part:
            continue
        if len(part) <= max_chars:
            if current_segment and len(current_segment) + len(part) + 1 <= max_chars:
                current_segment = f"{current_segment} {part}"
            else:
                if current_segment:
                    segments.append(current_segment)
                current_segment = part
        else:
            clause_parts = re.split(r"(?<=[,;])\s+", part)
            for cp in clause_parts:
                cp_trimmed = cp.strip()
                if not cp_trimmed:
                    continue
                if current_segment and len(current_segment) + len(cp_trimmed) + 1 <= max_chars:
                    current_segment = f"{current_segment} {cp_trimmed}"
                else:
                    if current_segment:
                        segments.append(current_segment)
                    current_segment = cp_trimmed[:max_chars]

    if current_segment:
        segments.append(current_segment)

    return segments if segments else [cleaned[:max_chars]]


def _parse_wav_pcm(segment: bytes) -> tuple[bytes, bytes]:
    """Parse a RIFF/WAVE payload into ``(fmt_chunk_bytes, raw_pcm_bytes)``."""
    if not segment or len(segment) < 12 or segment[0:4] != b"RIFF" or segment[8:12] != b"WAVE":
        raise ValueError("segment is not a RIFF/WAVE payload")

    pos = 12
    fmt: bytes | None = None
    while pos + 8 <= len(segment):
        chunk_id = segment[pos : pos + 4]
        declared = int.from_bytes(segment[pos + 4 : pos + 8], "little")
        body_start = pos + 8
        if chunk_id == b"fmt ":
            end = min(body_start + declared, len(segment))
            fmt = segment[body_start:end]
            pos = end + (declared & 1)
        elif chunk_id == b"data":
            if fmt is None:
                raise ValueError("data chunk before fmt chunk")
            declared_end = body_start + declared
            if declared == 0 or declared_end > len(segment):
                pcm = segment[body_start:]
            else:
                pcm = segment[body_start:declared_end]
            return fmt, pcm
        else:
            if declared <= 0:
                raise ValueError("malformed WAV chunk size")
            pos = body_start + declared + (declared & 1)
    raise ValueError("no data chunk found in WAV payload")


def _combine_wav_segments(wav_list: list[bytes]) -> bytes:
    """Combine multiple WAV payloads into one seamless WAV file."""
    if not wav_list:
        return b""
    if len(wav_list) == 1:
        return wav_list[0]

    parsed = [_parse_wav_pcm(seg) for seg in wav_list]
    fmt = parsed[0][0]
    if any(f != fmt for f, _ in parsed):
        raise ValueError("WAV segments have mismatched fmt chunks; refusing to splice")

    pcm = b"".join(p for _, p in parsed)
    if len(pcm) >= 0xFFFFFFFF - 36:
        raise ValueError("combined PCM payload exceeds RIFF size limits")
    if len(pcm) % 2:
        pcm += b"\x00"

    header = (
        b"RIFF"
        + struct.pack("<L", 36 + len(pcm))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<L", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<L", len(pcm))
    )
    return header + pcm


class GroqVoiceService:
    """Strict Groq-only voice service (Whisper STT + Orpheus TTS) with round-robin keys."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    @property
    def whisper_model(self) -> str:
        return self._settings.groq_whisper_model

    @property
    def tts_model(self) -> str:
        return self._settings.groq_tts_model

    def get_candidate_keys(self) -> list[str]:
        return self._settings.get_voice_api_keys()

    def health(self) -> VoiceHealthResponse:
        keys = self.get_candidate_keys()
        has_key = bool(keys)
        return VoiceHealthResponse(
            status="ok" if has_key else "degraded",
            stt_provider=f"groq-{self.whisper_model}",
            tts_provider=f"groq-{self.tts_model}",
            has_voice_key=has_key,
            voice_key_count=len(keys),
        )

    async def transcribe(
        self,
        audio_bytes: bytes,
        filename: str = "speech.webm",
        content_type: str = "audio/webm",
        language: str = "en",
    ) -> VoiceTranscriptionResponse:
        if not audio_bytes or len(audio_bytes) < 64:
            raise ValueError("Audio payload is empty or too short to contain speech.")

        keys = self.get_candidate_keys()
        if not keys:
            raise ValueError(
                "GROQ_VOICE_API_KEY is not configured on backend for voice transcription."
            )

        rotation = next_key_rotation(len(keys))
        ordered_slots = [(rotation + i) % len(keys) for i in range(len(keys))]

        files = {"file": (filename, audio_bytes, content_type)}
        data: dict[str, Any] = {
            "model": self.whisper_model,
            "response_format": "json",
            "temperature": "0",
            "prompt": STT_PROMPT,
        }
        if language:
            data["language"] = language

        last_error: str | None = None
        async with httpx.AsyncClient(timeout=30.0) as client:
            for slot in ordered_slots:
                headers = {"Authorization": f"Bearer {keys[slot]}"}
                try:
                    response = await client.post(
                        GROQ_AUDIO_TRANSCRIPTIONS_URL,
                        headers=headers,
                        data=data,
                        files=files,
                    )
                    if response.status_code == 200:
                        res_json = response.json()
                        return VoiceTranscriptionResponse(
                            text=str(res_json.get("text", "")).strip(),
                            language=res_json.get("language", language),
                            duration=res_json.get("duration"),
                            model=self.whisper_model,
                        )
                    err_text = response.text
                    logger.warning(
                        "[Groq Whisper] key_index=%d failed (HTTP %s). Trying next voice key.",
                        slot,
                        response.status_code,
                    )
                    last_error = f"HTTP {response.status_code}: {err_text[:200]}"
                    if response.status_code in {429, 401, 403, 500, 502, 503, 504}:
                        continue
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    last_error = str(exc)
                    continue

        raise RuntimeError(f"All Groq Whisper voice keys exhausted. Last error: {last_error}")

    async def naturalize_for_speech(self, text: str, user_query: str | None = None) -> str:
        """Turn verbose chat text into a warm, natural 1–3 sentence spoken summary.

        Uses the main Groq LLM key (strictly separate from the voice credential pool)
        when configured, and falls back deterministically to a concise 2-sentence
        spoken digest if offline or rate-limited.
        """
        cleaned = transform_speech_text(text).strip()
        if not cleaned:
            return cleaned
        # Short conversational replies (< 140 chars) already sound natural as-is.
        if len(cleaned) <= 140:
            return cleaned

        main_key = (self._settings.groq_api_key or "").strip()
        if main_key:
            prompt_path = self._settings.resolved_prompts_dir() / "voice_summary_v1.txt"
            system_prompt = (
                prompt_path.read_text(encoding="utf-8").strip()
                if prompt_path.exists()
                else (
                    "You are Onee, the friendly AI voice companion for AntBox Recruitment Intelligence. "
                    "Convert the assistant's factual answer into 2 to 3 short, natural spoken sentences under 48 words."
                )
            )
            user_prompt = (
                f"User asked: {user_query or 'recruitment question'}\n"
                f"Assistant answer:\n{cleaned[:1600]}\n\n"
                "Natural spoken reply:"
            )
            try:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {main_key}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": self._settings.groq_model or "openai/gpt-oss-120b",
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.35,
                            "max_tokens": 140,
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        spoken = (
                            (data.get("choices") or [{}])[0]
                            .get("message", {})
                            .get("content", "")
                            .strip()
                        )
                        spoken = transform_speech_text(spoken).strip('"').strip("'").strip()
                        if spoken and len(spoken) >= 12:
                            return spoken
            except Exception as exc:  # noqa: BLE001
                logger.warning("[Voice] Naturalizer LLM call skipped: %s", exc)

        # Deterministic concise fallback: keep the first 2 natural sentences.
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", cleaned) if s.strip()]
        concise = " ".join(sentences[:2])
        if len(concise) > 240:
            concise = concise[:237].rsplit(" ", 1)[0].rstrip(",;:") + "."
        return concise

    async def synthesize(
        self,
        request: VoiceSynthesisRequest,
    ) -> tuple[bytes, str]:
        cleaned = transform_speech_text(request.text).strip()
        if not cleaned:
            raise ValueError("Text payload cannot be empty.")

        if request.naturalize:
            cleaned = await self.naturalize_for_speech(cleaned, user_query=request.user_query)

        keys = self.get_candidate_keys()
        if not keys:
            raise ValueError(
                "GROQ_VOICE_API_KEY is not configured on backend for voice synthesis."
            )

        raw_voice = (request.voice or self._settings.groq_tts_voice or "autumn").strip().lower()
        chosen_voice = raw_voice if raw_voice in VALID_ORPHEUS_VOICES else "autumn"
        chosen_model = request.model or self.tts_model
        effective_format = (
            "wav" if "orpheus" in chosen_model.lower() else (request.response_format or "wav")
        )

        segments = _split_into_orpheus_segments(cleaned, max_chars=195)
        if not segments:
            segments = [cleaned[:195]]

        rotation = next_key_rotation(len(keys))

        async def synth_segment(client: httpx.AsyncClient, segment: str, seg_idx: int) -> bytes:
            primary = (rotation + seg_idx) % len(keys)
            order = [(primary + k) % len(keys) for k in range(len(keys))]
            seg_last_error: str | None = None
            for slot in order:
                payload = {
                    "model": chosen_model,
                    "input": segment,
                    "voice": chosen_voice,
                    "response_format": effective_format,
                }
                headers = {
                    "Authorization": f"Bearer {keys[slot]}",
                    "Content-Type": "application/json",
                }
                try:
                    response = await client.post(
                        GROQ_AUDIO_SPEECH_URL,
                        headers=headers,
                        json=payload,
                    )
                    if response.status_code == 200:
                        return response.content
                    seg_last_error = f"HTTP {response.status_code}: {response.text[:200]}"
                except httpx.HTTPError as exc:
                    seg_last_error = str(exc)
            raise RuntimeError(
                f"All voice keys exhausted for segment {seg_idx + 1}: {seg_last_error}"
            )

        async with httpx.AsyncClient(timeout=35.0) as client:
            audio_segments: list[bytes] = list(
                await asyncio.gather(
                    *(synth_segment(client, seg, i) for i, seg in enumerate(segments))
                )
            )

        content_type = "audio/wav" if effective_format == "wav" else f"audio/{effective_format}"
        if len(audio_segments) == 1:
            return audio_segments[0], content_type
        if effective_format != "wav":
            raise RuntimeError(
                f"Multi-segment {effective_format} synthesis is not supported; refusing to truncate."
            )
        return _combine_wav_segments(audio_segments), content_type
