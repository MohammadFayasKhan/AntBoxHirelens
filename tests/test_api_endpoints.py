"""FastAPI endpoint tests for GET /health and POST /shortlist (offline, no Gemini key)."""

from __future__ import annotations

import shutil
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def _make_client(real_data_dir: Path, tmp_path: Path) -> TestClient:
    src_db = Path("data/processed/antbox.duckdb")
    db_copy = tmp_path / "api_test.duckdb"
    shutil.copy2(src_db, db_copy)
    settings = Settings(
        data_dir=real_data_dir,
        db_path=db_copy,
        llm_provider="mock",
        llm_api_key=None,
    )
    return TestClient(create_app(settings))


def test_health_endpoint(real_data_dir: Path, tmp_path: Path) -> None:
    client = _make_client(real_data_dir, tmp_path)
    res = client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["database_ready"] is True
    assert body["candidates_count"] == 300
    assert body["profiles_count"] == 300
    assert body["requirements_count"] == 8
    assert body["llm_provider"] == "mock"


def test_shortlist_endpoint_completed_clarification_inline_and_errors(
    real_data_dir: Path, tmp_path: Path
) -> None:
    client = _make_client(real_data_dir, tmp_path)

    # Completed run
    r1 = client.post("/shortlist", json={"requirement_id": "REQ-01", "max_candidates": 5})
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["status"] == "completed"
    assert len(b1["shortlist"]) <= 5
    assert b1["run_id"] == b1["trace_id"]

    # Contradiction triggers typed clarification_required (REQ-06)
    r6 = client.post("/shortlist", json={"requirement_id": "REQ-06"})
    assert r6.status_code == 200
    b6 = r6.json()
    assert b6["status"] == "clarification_required"
    assert b6["unresolved_rule"] == "work_arrangement"
    assert b6["clarifying_question"].endswith("?")
    assert b6["shortlist"] == []

    # Inline requirement text supported offline
    r_inline = client.post(
        "/shortlist",
        json={
            "requirement_text": (
                "# Python Intern\n"
                "Must have: Python, SQL\n"
                "Batch 2028. Minimum CGPA 7.5.\n"
                "Work remote.\n"
                "Start date: 15 January 2027.\n"
            )
        },
    )
    assert r_inline.status_code == 200
    assert r_inline.json()["status"] == "completed"

    # Unknown requirement returns structured 404
    r404 = client.post("/shortlist", json={"requirement_id": "REQ-99"})
    assert r404.status_code == 404
    assert r404.json()["status"] == "failed"
    assert r404.json()["error_code"] == "requirement_not_found"

    # Invalid request providing both or neither returns 422
    assert client.post("/shortlist", json={}).status_code == 422
    assert (
        client.post(
            "/shortlist",
            json={"requirement_id": "REQ-01", "requirement_text": "hello"},
        ).status_code
        == 422
    )


def test_no_api_keys_mock_fallback_with_blank_env(
    real_data_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    """Verify Settings + FastAPI run cleanly with blank API-key env vars and explicit None kwargs."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("LLM_API_KEY", "")

    db_copy = tmp_path / "nokey_test.duckdb"
    shutil.copy2(Path("data/processed/antbox.duckdb"), db_copy)
    cfg = Settings(
        data_dir=real_data_dir,
        db_path=db_copy,
        gemini_api_key=None,
        groq_api_key=None,
        llm_api_key=None,
        llm_provider_mode="mock",
    )
    client = TestClient(create_app(cfg))
    assert client.get("/health").json()["llm_provider"] == "mock"
    resp = client.post("/shortlist", json={"requirement_id": "REQ-01"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "completed"
