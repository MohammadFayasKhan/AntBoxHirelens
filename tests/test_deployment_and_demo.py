"""Verification tests for synthetic demo seeding, secret scan, and Docker/CI privacy rules."""

from __future__ import annotations

from pathlib import Path

import duckdb
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from scripts.secret_scan import scan_repo
from scripts.seed_synthetic_demo import seed_synthetic_demo_db


def test_secret_scan_clean() -> None:
    findings = scan_repo()
    assert findings == [], f"Unexpected secret scan findings: {findings}"


def test_synthetic_demo_db_seeds_and_contains_zero_real_data(tmp_path: Path) -> None:
    demo_db = tmp_path / "demo.duckdb"
    counts = seed_synthetic_demo_db(demo_db, prompts_dir=Path("prompts"))
    assert counts["candidates"] == 5
    assert counts["resume_profiles"] == 5
    assert counts["inbox_classifications"] == 6
    assert counts["shortlist_runs"] == 2

    con = duckdb.connect(str(demo_db), read_only=True)
    try:
        ids = [r[0] for r in con.execute("SELECT candidate_id FROM candidates ORDER BY candidate_id").fetchall()]
        assert all(cid.startswith("SYN") for cid in ids)
    finally:
        con.close()

    client = TestClient(create_app(Settings(db_path=demo_db, synthetic_demo=True, auth_mode="dev_local")))
    dash = client.get("/api/v1/dashboard/summary")
    assert dash.status_code == 200
    assert dash.json()["synthetic_demo"] is True
    assert dash.json()["total_candidates"] == 5


def test_dockerignore_excludes_sensitive_paths() -> None:
    text = Path(".dockerignore").read_text(encoding="utf-8")
    for required in ("antbox_ai_pack/", "data/raw/", "data/processed/", ".env", "*.pdf", "*.duckdb"):
        assert required in text
