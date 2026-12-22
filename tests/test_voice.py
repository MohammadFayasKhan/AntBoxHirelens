"""Tests for the Groq Cloud Voice Service (Whisper STT + Orpheus TTS) and API routes."""

from __future__ import annotations

import struct
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.services.voice import (
    _combine_wav_segments,
    _split_into_orpheus_segments,
    transform_speech_text,
)


def _make_minimal_wav(pcm_bytes: bytes) -> bytes:
    fmt = struct.pack("<HHIIHH", 1, 1, 16000, 32000, 2, 16)
    return (
        b"RIFF"
        + struct.pack("<L", 36 + len(pcm_bytes))
        + b"WAVE"
        + b"fmt "
        + struct.pack("<L", len(fmt))
        + fmt
        + b"data"
        + struct.pack("<L", len(pcm_bytes))
        + pcm_bytes
    )


def test_transform_speech_text_cleans_markdown_and_tables() -> None:
    raw = "## Summary\n- **Candidate** S0001 has CGPA 8.50 (5/10).\n| Col | Val |\n| --- | --- |\n| A | 1 |"
    cleaned = transform_speech_text(raw)
    assert "Summary" not in cleaned
    assert "|" not in cleaned
    assert "C G P A" in cleaned
    assert "5 out of 10" in cleaned


def test_orpheus_segment_splitting_respects_limit() -> None:
    text = "First sentence here. " * 20
    segments = _split_into_orpheus_segments(text, max_chars=195)
    assert len(segments) >= 2
    assert all(len(s) <= 195 for s in segments)


def test_combine_wav_segments_splices_pcm_cleanly() -> None:
    w1 = _make_minimal_wav(b"\x01\x02\x03\x04")
    w2 = _make_minimal_wav(b"\x05\x06\x07\x08")
    combined = _combine_wav_segments([w1, w2])
    assert combined.startswith(b"RIFF")
    assert combined[8:12] == b"WAVE"
    assert combined.endswith(b"\x01\x02\x03\x04\x05\x06\x07\x08")


def test_voice_health_strict_credential_isolation(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "missing.duckdb",
        groq_api_key="main-key-only",
        groq_voice_api_key=None,
        groq_voice_api_1=None,
        groq_voice_api_2=None,
    )
    app = create_app(cfg)
    client = TestClient(app)
    resp = client.get("/api/v1/voice/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["has_voice_key"] is False
    assert body["voice_key_count"] == 0
    assert body["status"] == "degraded"
    assert body["stt_provider"] == "groq-whisper-large-v3"
    assert body["tts_provider"] == "groq-canopylabs/orpheus-v1-english"


def test_voice_health_counts_dedicated_keys(tmp_path: Path) -> None:
    cfg = Settings(
        db_path=tmp_path / "missing.duckdb",
        groq_voice_api_key="vkey-a",
        groq_voice_api_1="vkey-b",
        groq_voice_api_2="vkey-a",  # duplicate should be deduplicated
    )
    app = create_app(cfg)
    client = TestClient(app)
    resp = client.get("/api/v1/voice/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["has_voice_key"] is True
    assert body["voice_key_count"] == 2
    assert body["status"] == "ok"
