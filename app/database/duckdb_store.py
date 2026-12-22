"""Explicit DuckDB schema and transactional, idempotent ingestion."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from app.models.records import IngestedDatasetBundle

SCHEMA_VERSION = "1.0.0"

DATA_TABLES = (
    "candidates",
    "sprints",
    "inbox_messages",
    "requirement_documents",
    "resume_metadata",
    "dev_shortlist_labels",
    "dev_inbox_labels",
    "source_files_manifest",
    "malformed_records",
)

ALL_TABLES = (*DATA_TABLES, "ingestion_runs")

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS candidates (
    candidate_id VARCHAR PRIMARY KEY,
    name VARCHAR NOT NULL,
    university VARCHAR NOT NULL,
    program VARCHAR NOT NULL,
    batch INTEGER NOT NULL,
    cgpa DOUBLE NOT NULL,
    city VARCHAR NOT NULL,
    available_from DATE NOT NULL,
    role_preferences_raw VARCHAR NOT NULL,
    role_preferences_json JSON NOT NULL,
    email VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sprints (
    candidate_id VARCHAR PRIMARY KEY,
    sprint VARCHAR NOT NULL,
    score INTEGER NOT NULL,
    reviewer_note VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_messages (
    message_id VARCHAR PRIMARY KEY,
    channel VARCHAR NOT NULL,
    from_type VARCHAR NOT NULL,
    from_id VARCHAR NOT NULL,
    received_at TIMESTAMPTZ NOT NULL,
    subject VARCHAR NOT NULL,
    body VARCHAR NOT NULL,
    source_line_number INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS requirement_documents (
    requirement_id VARCHAR PRIMARY KEY,
    filename VARCHAR NOT NULL UNIQUE,
    doc_type VARCHAR NOT NULL,
    relative_path VARCHAR NOT NULL,
    raw_text VARCHAR NOT NULL,
    byte_size BIGINT NOT NULL,
    char_count INTEGER NOT NULL,
    line_count INTEGER NOT NULL,
    sha256 VARCHAR NOT NULL,
    encoding_valid BOOLEAN NOT NULL
);

CREATE TABLE IF NOT EXISTS resume_metadata (
    candidate_id VARCHAR PRIMARY KEY,
    filename VARCHAR NOT NULL UNIQUE,
    relative_path VARCHAR NOT NULL,
    byte_size BIGINT NOT NULL,
    char_count INTEGER NOT NULL,
    stripped_char_count INTEGER NOT NULL,
    line_count INTEGER NOT NULL,
    non_empty_line_count INTEGER NOT NULL,
    sha256 VARCHAR NOT NULL,
    encoding_valid BOOLEAN NOT NULL,
    is_empty BOOLEAN NOT NULL,
    is_nearly_empty BOOLEAN NOT NULL,
    missing_standard_sections BOOLEAN NOT NULL,
    extracted_email_count INTEGER NOT NULL,
    email_mismatch_with_form BOOLEAN NOT NULL,
    email_shared_with_other_candidate BOOLEAN NOT NULL,
    extracted_cgpa DOUBLE,
    cgpa_found_count INTEGER NOT NULL,
    cgpa_mismatch_with_form BOOLEAN NOT NULL,
    cgpa_abs_diff DOUBLE,
    extracted_link_count INTEGER NOT NULL,
    has_malformed_link BOOLEAN NOT NULL,
    malformed_link_reasons_json JSON NOT NULL,
    has_duplicate_link BOOLEAN NOT NULL,
    prompt_injection_flagged BOOLEAN NOT NULL,
    prompt_injection_patterns_json JSON NOT NULL
);

CREATE TABLE IF NOT EXISTS dev_shortlist_labels (
    requirement_id VARCHAR NOT NULL,
    rank INTEGER NOT NULL,
    candidate_id VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL,
    PRIMARY KEY (requirement_id, rank),
    UNIQUE (requirement_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS dev_inbox_labels (
    message_id VARCHAR PRIMARY KEY,
    category VARCHAR NOT NULL,
    handoff BOOLEAN NOT NULL,
    note VARCHAR NOT NULL,
    source_row_number INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS source_files_manifest (
    relative_path VARCHAR PRIMARY KEY,
    dataset_name VARCHAR NOT NULL,
    byte_size BIGINT NOT NULL,
    sha256 VARCHAR NOT NULL,
    record_count INTEGER
);

CREATE TABLE IF NOT EXISTS malformed_records (
    dataset_name VARCHAR NOT NULL,
    source_path VARCHAR NOT NULL,
    row_number INTEGER NOT NULL,
    raw_payload VARCHAR NOT NULL,
    error_message VARCHAR NOT NULL,
    PRIMARY KEY (dataset_name, source_path, row_number)
);

CREATE TABLE IF NOT EXISTS ingestion_runs (
    dataset_fingerprint_sha256 VARCHAR PRIMARY KEY,
    schema_version VARCHAR NOT NULL,
    ingested_at TIMESTAMPTZ NOT NULL,
    counts_json JSON NOT NULL
);
"""


def initialize_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all Phase 1 tables idempotently."""
    con.execute(SCHEMA_DDL)


def get_table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Return exact row counts for all Phase 1 tables."""
    counts: dict[str, int] = {}
    for table in ALL_TABLES:
        row = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        counts[table] = int(row[0]) if row is not None else 0
    return counts


def _executemany_if_nonempty(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    params: list[tuple],
) -> None:
    """Execute a bulk insert only when ``params`` is non-empty (DuckDB rejects empty lists)."""
    if params:
        con.executemany(sql, params)


def ingest_dataset_transactional(
    db_path: Path,
    bundle: IngestedDatasetBundle,
    *,
    _after_inserts_hook: Callable[[duckdb.DuckDBPyConnection], None] | None = None,
) -> dict[str, int]:
    """Load an ``IngestedDatasetBundle`` into DuckDB atomically and idempotently.

    Running this twice on the same dataset leaves every table with identical row
    counts and zero duplicate rows. If any error occurs before commit, all
    changes in the transaction are rolled back.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        initialize_schema(con)
        con.execute("BEGIN TRANSACTION")
        try:
            for table in DATA_TABLES:
                con.execute(f"DELETE FROM {table}")

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO candidates (
                    candidate_id, name, university, program, batch, cgpa, city,
                    available_from, role_preferences_raw, role_preferences_json,
                    email, source_row_number
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c.candidate_id,
                        c.name,
                        c.university,
                        c.program,
                        c.batch,
                        c.cgpa,
                        c.city,
                        c.available_from,
                        c.role_preferences_raw,
                        json.dumps(c.role_preferences),
                        c.email,
                        c.source_row_number,
                    )
                    for c in sorted(bundle.candidates, key=lambda r: r.candidate_id)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO sprints (
                    candidate_id, sprint, score, reviewer_note, source_row_number
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (s.candidate_id, s.sprint, s.score, s.reviewer_note, s.source_row_number)
                    for s in sorted(bundle.sprints, key=lambda r: r.candidate_id)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO inbox_messages (
                    message_id, channel, from_type, from_id, received_at,
                    subject, body, source_line_number
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        m.message_id,
                        m.channel,
                        m.from_type,
                        m.from_id,
                        m.received_at,
                        m.subject,
                        m.body,
                        m.source_line_number,
                    )
                    for m in sorted(bundle.inbox_messages, key=lambda r: r.message_id)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO requirement_documents (
                    requirement_id, filename, doc_type, relative_path, raw_text,
                    byte_size, char_count, line_count, sha256, encoding_valid
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        d.requirement_id,
                        d.filename,
                        d.doc_type,
                        d.relative_path,
                        d.raw_text,
                        d.byte_size,
                        d.char_count,
                        d.line_count,
                        d.sha256,
                        d.encoding_valid,
                    )
                    for d in sorted(bundle.requirement_docs, key=lambda r: r.requirement_id)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO resume_metadata (
                    candidate_id, filename, relative_path, byte_size, char_count,
                    stripped_char_count, line_count, non_empty_line_count, sha256,
                    encoding_valid, is_empty, is_nearly_empty, missing_standard_sections,
                    extracted_email_count, email_mismatch_with_form,
                    email_shared_with_other_candidate, extracted_cgpa, cgpa_found_count,
                    cgpa_mismatch_with_form, cgpa_abs_diff, extracted_link_count,
                    has_malformed_link, malformed_link_reasons_json, has_duplicate_link,
                    prompt_injection_flagged, prompt_injection_patterns_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        m.candidate_id,
                        m.filename,
                        m.relative_path,
                        m.byte_size,
                        m.char_count,
                        m.stripped_char_count,
                        m.line_count,
                        m.non_empty_line_count,
                        m.sha256,
                        m.encoding_valid,
                        m.is_empty,
                        m.is_nearly_empty,
                        m.missing_standard_sections,
                        m.extracted_email_count,
                        m.email_mismatch_with_form,
                        m.email_shared_with_other_candidate,
                        m.extracted_cgpa,
                        m.cgpa_found_count,
                        m.cgpa_mismatch_with_form,
                        m.cgpa_abs_diff,
                        m.extracted_link_count,
                        m.has_malformed_link,
                        json.dumps(m.malformed_link_reasons),
                        m.has_duplicate_link,
                        m.prompt_injection_flagged,
                        json.dumps(m.prompt_injection_patterns),
                    )
                    for m in sorted(bundle.resume_metadata, key=lambda r: r.candidate_id)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO dev_shortlist_labels (
                    requirement_id, rank, candidate_id, source_row_number
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    (r.requirement_id, r.rank, r.candidate_id, r.source_row_number)
                    for r in sorted(
                        bundle.dev_shortlist_labels, key=lambda x: (x.requirement_id, x.rank)
                    )
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO dev_inbox_labels (
                    message_id, category, handoff, note, source_row_number
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (r.message_id, r.category, r.handoff, r.note, r.source_row_number)
                    for r in sorted(bundle.dev_inbox_labels, key=lambda x: x.message_id)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO source_files_manifest (
                    relative_path, dataset_name, byte_size, sha256, record_count
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (s.relative_path, s.dataset_name, s.byte_size, s.sha256, s.record_count)
                    for s in sorted(bundle.source_manifest, key=lambda x: x.relative_path)
                ],
            )

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO malformed_records (
                    dataset_name, source_path, row_number, raw_payload, error_message
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (m.dataset_name, m.source_path, m.row_number, m.raw_payload, m.error_message)
                    for m in sorted(
                        bundle.malformed_records,
                        key=lambda x: (x.dataset_name, x.source_path, x.row_number),
                    )
                ],
            )

            if _after_inserts_hook is not None:
                _after_inserts_hook(con)

            counts_snapshot = {
                "candidates": len(bundle.candidates),
                "sprints": len(bundle.sprints),
                "inbox_messages": len(bundle.inbox_messages),
                "requirement_documents": len(bundle.requirement_docs),
                "resume_metadata": len(bundle.resume_metadata),
                "dev_shortlist_labels": len(bundle.dev_shortlist_labels),
                "dev_inbox_labels": len(bundle.dev_inbox_labels),
                "source_files_manifest": len(bundle.source_manifest),
                "malformed_records": len(bundle.malformed_records),
            }
            con.execute(
                """
                INSERT OR REPLACE INTO ingestion_runs (
                    dataset_fingerprint_sha256, schema_version, ingested_at, counts_json
                ) VALUES (?, ?, ?, ?)
                """,
                [
                    bundle.dataset_fingerprint_sha256,
                    bundle.schema_version,
                    datetime.now(UTC),
                    json.dumps(counts_snapshot, sort_keys=True),
                ],
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

        return get_table_counts(con)
    finally:
        con.close()
