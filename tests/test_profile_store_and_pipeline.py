"""Tests for Phase 2 DuckDB persistence, idempotency, real 300-resume run, and privacy."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from app.config import Settings
from app.database.duckdb_store import ALL_TABLES, get_table_counts, ingest_dataset_transactional
from app.database.profile_store import (
    ALL_PROFILE_TABLES,
    get_profile_table_counts,
    save_profiles_transactional,
)
from app.extraction.pipeline import run_resume_extraction_pipeline
from app.ingestion.parsers import parse_candidates_csv
from app.ingestion.pipeline import load_and_audit_dataset


def test_phase2_store_preserves_phase1_tables_and_is_idempotent(
    mini_data_pack: Path, tmp_path: Path
) -> None:
    db_path = tmp_path / "combined.duckdb"
    bundle, _ = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    phase1_before = ingest_dataset_transactional(db_path, bundle)

    settings = Settings(llm_provider="mock")
    _, report_1, counts_1 = run_resume_extraction_pipeline(
        data_dir=mini_data_pack,
        db_path=db_path,
        reports_dir=tmp_path / "reports",
        prompts_dir=Path("prompts"),
        settings=settings,
        write_db=True,
    )
    _, report_2, counts_2 = run_resume_extraction_pipeline(
        data_dir=mini_data_pack,
        db_path=db_path,
        reports_dir=tmp_path / "reports",
        prompts_dir=Path("prompts"),
        settings=settings,
        write_db=True,
    )

    assert counts_1 == counts_2
    assert report_1.run_key == report_2.run_key
    assert counts_1["resume_profiles"] == 5
    assert counts_1["extraction_runs"] == 1

    con = duckdb.connect(str(db_path))
    try:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        assert set(ALL_TABLES).issubset(tables)
        assert set(ALL_PROFILE_TABLES).issubset(tables)
        assert get_table_counts(con) == phase1_before
    finally:
        con.close()


def test_phase2_store_rolls_back_on_error(mini_data_pack: Path, tmp_path: Path) -> None:
    db_path = tmp_path / "rollback_p2.duckdb"
    settings = Settings(llm_provider="mock")
    profiles, report, initial_counts = run_resume_extraction_pipeline(
        data_dir=mini_data_pack,
        db_path=db_path,
        reports_dir=tmp_path / "reports",
        prompts_dir=Path("prompts"),
        settings=settings,
        write_db=True,
    )

    def _boom(con: duckdb.DuckDBPyConnection) -> None:
        con.execute("DELETE FROM resume_profiles")
        raise RuntimeError("Simulated Phase 2 write failure")

    with pytest.raises(RuntimeError, match="Simulated Phase 2 write failure"):
        save_profiles_transactional(
            db_path,
            profiles,
            run_key=report.run_key,
            dataset_fingerprint_sha256=report.dataset_fingerprint_sha256,
            provider_name=report.provider_name,
            model_name=report.model_name,
            prompt_version=report.prompt_version,
            prompt_sha256=report.prompt_sha256,
            summary_dict=report.totals,
            _after_inserts_hook=_boom,
        )

    con = duckdb.connect(str(db_path))
    try:
        assert get_profile_table_counts(con) == initial_counts
    finally:
        con.close()


def test_real_300_resumes_exact_spans_and_zero_pii_report(
    real_data_dir: Path, tmp_path: Path
) -> None:
    reports_dir = tmp_path / "reports"
    profiles, report, _ = run_resume_extraction_pipeline(
        data_dir=real_data_dir,
        db_path=tmp_path / "real_test.duckdb",
        reports_dir=reports_dir,
        prompts_dir=Path("prompts"),
        settings=Settings(llm_provider="mock"),
        write_db=True,
    )

    assert len(profiles) == 300
    assert report.evidence_validation["exact_slice_validation_rate"] == 1.0
    assert report.evidence_validation["spans_verified_exact_slice"] == (
        report.evidence_validation["spans_total"]
    )
    assert report.confidence_methodology["statistically_calibrated"] is False
    assert report.contains_pii is False

    # Verify zero PII leaks into generated JSON or Markdown reports.
    json_text = (reports_dir / "resume_extraction_report.json").read_text(encoding="utf-8")
    md_text = (reports_dir / "resume_extraction_report.md").read_text(encoding="utf-8")
    combined_lower = (json_text + "\n" + md_text).lower()
    assert json.loads(json_text)["contains_pii"] is False

    candidates, _ = parse_candidates_csv(real_data_dir / "candidates.csv")
    leaked_ids = sum(1 for c in candidates if c.candidate_id.lower() in combined_lower)
    leaked_names = sum(
        1 for c in candidates if len(c.name) >= 5 and c.name.lower() in combined_lower
    )
    leaked_emails = sum(1 for c in candidates if c.email.lower() in combined_lower)
    assert leaked_ids == 0, f"Detected {leaked_ids} candidate ID(s) in report"
    assert leaked_names == 0, f"Detected {leaked_names} candidate name(s) in report"
    assert leaked_emails == 0, f"Detected {leaked_emails} candidate email(s) in report"
