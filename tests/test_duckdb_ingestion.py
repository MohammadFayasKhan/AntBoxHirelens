"""Tests for DuckDB ingestion, idempotency, rollback, hash stability, and privacy."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from app.database.duckdb_store import ALL_TABLES, get_table_counts, ingest_dataset_transactional
from app.ingestion.parsers import parse_candidates_csv, sha256_file
from app.ingestion.pipeline import load_and_audit_dataset, write_audit_reports


def test_duckdb_ingestion_schema_and_idempotency(mini_data_pack: Path, tmp_path: Path) -> None:
    bundle, _ = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    db_path = tmp_path / "test_antbox.duckdb"

    counts_run_1 = ingest_dataset_transactional(db_path, bundle)
    counts_run_2 = ingest_dataset_transactional(db_path, bundle)

    assert counts_run_1 == counts_run_2
    assert counts_run_1 == {
        "candidates": 5,
        "sprints": 3,
        "inbox_messages": 4,
        "requirement_documents": 2,
        "resume_metadata": 5,
        "dev_shortlist_labels": 3,
        "dev_inbox_labels": 2,
        "source_files_manifest": 12,
        "malformed_records": 0,
        "ingestion_runs": 1,
    }

    con = duckdb.connect(str(db_path))
    try:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        assert set(ALL_TABLES).issubset(tables)
        # Verify sprint left join returns expected counts
        joined = con.execute(
            "SELECT COUNT(*) FROM candidates c LEFT JOIN sprints s ON c.candidate_id = s.candidate_id"
        ).fetchone()[0]
        matched = con.execute(
            "SELECT COUNT(*) FROM candidates c INNER JOIN sprints s ON c.candidate_id = s.candidate_id"
        ).fetchone()[0]
        assert joined == 5
        assert matched == 3
    finally:
        con.close()


def test_duckdb_ingestion_rolls_back_on_error(mini_data_pack: Path, tmp_path: Path) -> None:
    bundle, _ = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    db_path = tmp_path / "rollback_test.duckdb"

    initial_counts = ingest_dataset_transactional(db_path, bundle)

    def _boom(con: duckdb.DuckDBPyConnection) -> None:
        con.execute("DELETE FROM candidates")
        raise RuntimeError("Simulated failure mid-transaction")

    with pytest.raises(RuntimeError, match="Simulated failure"):
        ingest_dataset_transactional(db_path, bundle, _after_inserts_hook=_boom)

    con = duckdb.connect(str(db_path))
    try:
        assert get_table_counts(con) == initial_counts
    finally:
        con.close()


def test_source_file_hash_stability_after_ingestion(mini_data_pack: Path, tmp_path: Path) -> None:
    files = sorted(p for p in mini_data_pack.rglob("*") if p.is_file())
    hashes_before = {p.relative_to(mini_data_pack): sha256_file(p) for p in files}

    bundle, _ = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    ingest_dataset_transactional(tmp_path / "hash_test.duckdb", bundle)

    hashes_after = {p.relative_to(mini_data_pack): sha256_file(p) for p in files}
    assert hashes_before == hashes_after


def test_real_data_pack_privacy_guard_no_pii_in_reports(
    real_data_dir: Path, tmp_path: Path
) -> None:
    """Verify generated JSON and Markdown audit reports contain zero candidate PII."""
    _, report = load_and_audit_dataset(real_data_dir, expected_requirement_count=8)
    json_path, md_path = write_audit_reports(report, tmp_path / "reports")

    json_text = json_path.read_text(encoding="utf-8")
    md_text = md_path.read_text(encoding="utf-8")
    combined_lower = (json_text + "\n" + md_text).lower()

    # Validate JSON parses cleanly and declares contains_pii == False
    parsed = json.loads(json_text)
    assert parsed["summary"]["contains_pii"] is False

    candidates, _ = parse_candidates_csv(real_data_dir / "candidates.csv")
    leaked_ids = sum(1 for c in candidates if c.candidate_id.lower() in combined_lower)
    leaked_names = sum(1 for c in candidates if len(c.name) >= 5 and c.name.lower() in combined_lower)
    leaked_emails = sum(1 for c in candidates if c.email.lower() in combined_lower)

    assert leaked_ids == 0, f"Detected {leaked_ids} candidate ID(s) in audit report"
    assert leaked_names == 0, f"Detected {leaked_names} candidate name(s) in audit report"
    assert leaked_emails == 0, f"Detected {leaked_emails} candidate email(s) in audit report"
