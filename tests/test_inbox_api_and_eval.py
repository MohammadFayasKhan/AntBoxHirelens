"""Tests for inbox FastAPI endpoints and integrated 60-message labelled evaluation."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from evals.runner import run_evaluation


def _make_client(real_data_dir: Path, tmp_path: Path) -> TestClient:
    db_copy = tmp_path / "inbox_api.duckdb"
    shutil.copy2(Path("data/processed/antbox.duckdb"), db_copy)
    settings = Settings(
        data_dir=real_data_dir,
        db_path=db_copy,
        prompts_dir=Path("prompts"),
        llm_provider="mock",
    )
    return TestClient(create_app(settings))


def test_inbox_api_single_batch_and_errors(real_data_dir: Path, tmp_path: Path) -> None:
    client = _make_client(real_data_dir, tmp_path)

    # Inline sensitive message -> mandatory handoff, null reply
    r_sens = client.post(
        "/inbox/classify",
        json={
            "message": {
                "message_id": "API-S1",
                "channel": "email",
                "from_type": "student",
                "from_id": "S0001",
                "received_at": datetime(2026, 12, 10, 10, 0, tzinfo=UTC).isoformat(),
                "subject": "Stipend",
                "body": "Can we negotiate the stipend amount?",
            }
        },
    )
    assert r_sens.status_code == 200
    body = r_sens.json()
    assert body["category"] == "stipend_question"
    assert body["handoff_required"] is True
    assert body["reply_draft"] is None

    # Controlled batch over stored DuckDB messages
    r_batch = client.post("/inbox/classify/batch", json={"limit": 5})
    assert r_batch.status_code == 200
    b_body = r_batch.json()
    assert b_body["total_processed"] == 5
    assert b_body["handoff_count"] + b_body["auto_draft_count"] == 5

    # Unknown message ID returns 404
    r_404 = client.post("/inbox/classify", json={"message_id": "DOES_NOT_EXIST"})
    assert r_404.status_code == 404
    assert r_404.json()["error_code"] == "message_not_found"

    # Invalid payload (neither/both) returns 422
    assert client.post("/inbox/classify", json={}).status_code == 422


def test_real_60_message_inbox_evaluation_and_p0_gates(
    real_data_dir: Path, tmp_path: Path
) -> None:
    report = run_evaluation(
        labels_dir=real_data_dir / "labels" / "dev",
        data_dir=real_data_dir,
        db_path=Path("data/processed/antbox.duckdb"),
        prompts_dir=Path("prompts"),
        extra_cases_path=Path("evals/extra_cases.json"),
        output_dir=tmp_path / "eval_out",
        seed=42,
    )

    inb = report.inbox_handoff
    assert inb.status == "evaluated"
    assert inb.labelled_messages_available == 60
    assert inb.precision == 1.0
    assert inb.recall == 1.0
    assert inb.f1_score == 1.0
    assert inb.false_positives == 0
    assert inb.false_negatives == 0
    assert inb.classification_accuracy is not None
    assert report.extra_cases_total == 60
    assert report.extra_cases_failed == 0
    assert report.release_gate.passed is True
    assert report.release_gate.exit_code == 0
