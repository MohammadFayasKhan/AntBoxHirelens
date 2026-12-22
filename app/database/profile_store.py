"""Phase 2 DuckDB extension tables preserving all Phase 1 tables intact."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from app.database.duckdb_store import _executemany_if_nonempty
from app.models.profiles import PROFILE_SCHEMA_VERSION, ResumeProfile

PROFILE_DATA_TABLES = (
    "resume_profiles",
    "profile_evidence_spans",
    "profile_quality_flags",
    "human_review_queue",
)

ALL_PROFILE_TABLES = (*PROFILE_DATA_TABLES, "extraction_runs")

PROFILE_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS resume_profiles (
    candidate_id VARCHAR PRIMARY KEY,
    source_file VARCHAR NOT NULL,
    source_sha256 VARCHAR NOT NULL,
    schema_version VARCHAR NOT NULL,
    extraction_status VARCHAR NOT NULL,
    form_cgpa DOUBLE NOT NULL,
    resume_cgpa DOUBLE,
    effective_cgpa DOUBLE NOT NULL,
    cgpa_mismatch BOOLEAN NOT NULL,
    skills_total_count INTEGER NOT NULL,
    skills_demonstrated_count INTEGER NOT NULL,
    projects_count INTEGER NOT NULL,
    internships_count INTEGER NOT NULL,
    links_count INTEGER NOT NULL,
    overall_confidence DOUBLE NOT NULL,
    confidence_is_heuristic BOOLEAN NOT NULL,
    needs_human_review BOOLEAN NOT NULL,
    review_reasons_json JSON NOT NULL,
    profile_json JSON NOT NULL,
    provider_name VARCHAR NOT NULL,
    model_name VARCHAR NOT NULL,
    prompt_version VARCHAR NOT NULL,
    run_key VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_evidence_spans (
    candidate_id VARCHAR NOT NULL,
    span_index INTEGER NOT NULL,
    evidence_type VARCHAR NOT NULL,
    section VARCHAR NOT NULL,
    line_id VARCHAR,
    start_char INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    quote VARCHAR NOT NULL,
    confidence DOUBLE NOT NULL,
    PRIMARY KEY (candidate_id, span_index)
);

CREATE TABLE IF NOT EXISTS profile_quality_flags (
    candidate_id VARCHAR NOT NULL,
    flag_index INTEGER NOT NULL,
    flag_code VARCHAR NOT NULL,
    severity VARCHAR NOT NULL,
    requires_review BOOLEAN NOT NULL,
    reason VARCHAR NOT NULL,
    line_id VARCHAR,
    start_char INTEGER,
    end_char INTEGER,
    PRIMARY KEY (candidate_id, flag_index)
);

CREATE TABLE IF NOT EXISTS human_review_queue (
    candidate_id VARCHAR PRIMARY KEY,
    extraction_status VARCHAR NOT NULL,
    overall_confidence DOUBLE NOT NULL,
    highest_severity VARCHAR NOT NULL,
    reasons_json JSON NOT NULL,
    flag_codes_json JSON NOT NULL,
    source_sha256 VARCHAR NOT NULL,
    run_key VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS extraction_runs (
    run_key VARCHAR PRIMARY KEY,
    dataset_fingerprint_sha256 VARCHAR NOT NULL,
    schema_version VARCHAR NOT NULL,
    provider_name VARCHAR NOT NULL,
    model_name VARCHAR NOT NULL,
    prompt_version VARCHAR NOT NULL,
    prompt_sha256 VARCHAR NOT NULL,
    executed_at TIMESTAMPTZ NOT NULL,
    summary_json JSON NOT NULL
);
"""

SEVERITY_RANK = {"info": 0, "warning": 1, "high": 2, "critical": 3}


def initialize_profile_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all Phase 2 profile tables without modifying Phase 1 tables."""
    con.execute(PROFILE_SCHEMA_DDL)


def get_profile_table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Return exact row counts for all Phase 2 tables."""
    counts: dict[str, int] = {}
    for table in ALL_PROFILE_TABLES:
        row = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        counts[table] = int(row[0]) if row is not None else 0
    return counts


def _highest_severity(profile: ResumeProfile) -> str:
    if not profile.quality_flags:
        return "info"
    return max(
        (flag.severity for flag in profile.quality_flags),
        key=lambda sev: SEVERITY_RANK.get(sev, 0),
    )


def save_profiles_transactional(
    db_path: Path,
    profiles: list[ResumeProfile],
    *,
    run_key: str,
    dataset_fingerprint_sha256: str,
    provider_name: str,
    model_name: str,
    prompt_version: str,
    prompt_sha256: str,
    summary_dict: dict[str, object],
    _after_inserts_hook: Callable[[duckdb.DuckDBPyConnection], None] | None = None,
) -> dict[str, int]:
    """Persist Phase 2 profiles atomically and idempotently in DuckDB.

    Only Phase 2 data tables are refreshed inside the transaction; every Phase 1 table
    remains completely untouched. ``extraction_runs`` is keyed by ``run_key`` so
    repeated runs with identical inputs produce zero duplicate rows.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        initialize_profile_schema(con)
        con.execute("BEGIN TRANSACTION")
        try:
            for table in PROFILE_DATA_TABLES:
                con.execute(f"DELETE FROM {table}")

            sorted_profiles = sorted(profiles, key=lambda p: p.candidate_id)

            profile_rows = [
                (
                    p.candidate_id,
                    p.source_file,
                    p.source_sha256,
                    p.schema_version,
                    p.extraction_status,
                    p.cgpa.form_cgpa,
                    p.cgpa.resume_cgpa,
                    p.cgpa.effective_cgpa,
                    p.cgpa.has_mismatch,
                    len(p.skills),
                    sum(1 for s in p.skills if s.is_demonstrated),
                    len(p.projects),
                    len(p.internships),
                    len(p.links),
                    p.overall_confidence,
                    p.confidence_is_heuristic,
                    p.needs_human_review,
                    json.dumps(p.review_reasons),
                    json.dumps(p.model_dump(mode="json")),
                    p.processing.provider_name,
                    p.processing.model_name,
                    p.processing.prompt_version,
                    run_key,
                )
                for p in sorted_profiles
            ]

            span_rows: list[tuple[object, ...]] = []
            flag_rows: list[tuple[object, ...]] = []
            review_rows: list[tuple[object, ...]] = []

            for p in sorted_profiles:
                for idx, span in enumerate(p.iter_all_evidence_spans()):
                    span_rows.append(
                        (
                            p.candidate_id,
                            idx,
                            span.evidence_type,
                            span.section,
                            span.line_id,
                            span.start_char,
                            span.end_char,
                            span.quote,
                            span.confidence,
                        )
                    )
                for idx, flag in enumerate(p.quality_flags):
                    flag_rows.append(
                        (
                            p.candidate_id,
                            idx,
                            flag.flag_code,
                            flag.severity,
                            flag.requires_review,
                            flag.reason,
                            flag.evidence.line_id if flag.evidence else None,
                            flag.evidence.start_char if flag.evidence else None,
                            flag.evidence.end_char if flag.evidence else None,
                        )
                    )
                if p.needs_human_review:
                    flag_codes = sorted({flag.flag_code for flag in p.quality_flags})
                    review_rows.append(
                        (
                            p.candidate_id,
                            p.extraction_status,
                            p.overall_confidence,
                            _highest_severity(p),
                            json.dumps(p.review_reasons),
                            json.dumps(flag_codes),
                            p.source_sha256,
                            run_key,
                        )
                    )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO resume_profiles (
                    candidate_id, source_file, source_sha256, schema_version,
                    extraction_status, form_cgpa, resume_cgpa, effective_cgpa,
                    cgpa_mismatch, skills_total_count, skills_demonstrated_count,
                    projects_count, internships_count, links_count, overall_confidence,
                    confidence_is_heuristic, needs_human_review, review_reasons_json,
                    profile_json, provider_name, model_name, prompt_version, run_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                profile_rows,
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO profile_evidence_spans (
                    candidate_id, span_index, evidence_type, section, line_id,
                    start_char, end_char, quote, confidence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                span_rows,
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO profile_quality_flags (
                    candidate_id, flag_index, flag_code, severity, requires_review,
                    reason, line_id, start_char, end_char
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                flag_rows,
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO human_review_queue (
                    candidate_id, extraction_status, overall_confidence, highest_severity,
                    reasons_json, flag_codes_json, source_sha256, run_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                review_rows,
            )

            if _after_inserts_hook is not None:
                _after_inserts_hook(con)

            con.execute(
                """
                INSERT OR REPLACE INTO extraction_runs (
                    run_key, dataset_fingerprint_sha256, schema_version, provider_name,
                    model_name, prompt_version, prompt_sha256, executed_at, summary_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    run_key,
                    dataset_fingerprint_sha256,
                    PROFILE_SCHEMA_VERSION,
                    provider_name,
                    model_name,
                    prompt_version,
                    prompt_sha256,
                    datetime.now(UTC),
                    json.dumps(summary_dict, sort_keys=True),
                ],
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

        return get_profile_table_counts(con)
    finally:
        con.close()
