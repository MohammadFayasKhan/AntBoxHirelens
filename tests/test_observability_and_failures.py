"""Observability, security middleware, readiness, and failure-mode tests."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.services.observability import redact_sensitive_log_text


def test_correlation_id_security_headers_and_redaction(tmp_path: Path) -> None:
    missing_db = tmp_path / "does_not_exist.duckdb"
    client = TestClient(create_app(Settings(db_path=missing_db, auth_mode="dev_local")))

    # Missing DB degrades /health and returns 503 on /ready safely
    r_health = client.get("/health", headers={"X-Correlation-ID": "CORR-TEST-123"})
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "degraded"
    assert r_health.headers["X-Correlation-ID"] == "CORR-TEST-123"
    assert r_health.headers["X-Content-Type-Options"] == "nosniff"
    assert r_health.headers["X-Frame-Options"] == "DENY"

    r_ready = client.get("/ready")
    assert r_ready.status_code == 503
    assert r_ready.json()["ready"] is False

    # Log redactor strips Gemini/Groq/Bearer secrets
    sample = "Err AIzaSy1234567890123456789012345 gsk_123456789012345678901234 Bearer eyJhbGciOiJIUzI1NiJ9.payload"
    red = redact_sensitive_log_text(sample)
    assert "AIzaSy" not in red
    assert "gsk_" not in red
    assert "eyJhbGciOi" not in red


def test_rate_limiter_enforces_limit_while_exempting_health(tmp_path: Path) -> None:
    missing_db = tmp_path / "missing.duckdb"
    client = TestClient(
        create_app(Settings(db_path=missing_db, auth_mode="dev_local", rate_limit_per_minute=10))
    )
    # 10 API requests allowed, 11th returns 429
    codes = [client.get("/api/v1/ai/providers/health").status_code for _ in range(12)]
    assert 429 in codes
    # /health and static/SPA GET navigations stay exempt from the API rate-limit bucket
    assert client.get("/health").status_code == 200
    assert client.get("/").status_code == 200
