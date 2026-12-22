"""Phase 3 DuckDB schema and transactional, idempotent storage for shortlists and traces.

All 7 tables defined here are strictly additive: Phase 1 and Phase 2 tables are never
modified or truncated by shortlist runs.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import duckdb

from app.database.duckdb_store import _executemany_if_nonempty
from app.models.shortlist import (
    ExecutionTrace,
    NormalizedRequirement,
    ShortlistResponse,
)

SHORTLIST_TABLES = (
    "normalized_requirements",
    "requirement_source_clauses",
    "shortlist_runs",
    "eligibility_decisions",
    "shortlist_candidates",
    "shortlist_evidence_references",
    "execution_traces",
)

SHORTLIST_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS normalized_requirements (
    requirement_id VARCHAR PRIMARY KEY,
    source_doc_id VARCHAR NOT NULL,
    doc_type VARCHAR NOT NULL,
    partner_name VARCHAR,
    role_title VARCHAR NOT NULL,
    must_have_skills_json JSON NOT NULL,
    nice_to_have_skills_json JSON NOT NULL,
    eligible_batches_json JSON NOT NULL,
    min_cgpa DOUBLE,
    cgpa_policy VARCHAR NOT NULL,
    work_arrangement VARCHAR NOT NULL,
    work_location VARCHAR,
    start_date DATE,
    other_constraints_json JSON NOT NULL,
    contradictions_json JSON NOT NULL,
    missing_critical_fields_json JSON NOT NULL,
    needs_clarification BOOLEAN NOT NULL,
    clarifying_question VARCHAR,
    unresolved_rule VARCHAR,
    source_sha256 VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS requirement_source_clauses (
    requirement_id VARCHAR NOT NULL,
    clause_index INTEGER NOT NULL,
    field_name VARCHAR NOT NULL,
    source_doc_id VARCHAR NOT NULL,
    start_char INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    quote VARCHAR NOT NULL,
    PRIMARY KEY (requirement_id, clause_index)
);

CREATE TABLE IF NOT EXISTS shortlist_runs (
    run_id VARCHAR PRIMARY KEY,
    requirement_id VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    executed_at TIMESTAMPTZ NOT NULL,
    candidates_considered INTEGER NOT NULL,
    candidates_eligible INTEGER NOT NULL,
    candidates_requiring_review INTEGER NOT NULL,
    candidates_shortlisted INTEGER NOT NULL,
    clarifying_question VARCHAR,
    unresolved_rule VARCHAR,
    error_code VARCHAR,
    error_message VARCHAR
);

CREATE TABLE IF NOT EXISTS eligibility_decisions (
    run_id VARCHAR NOT NULL,
    candidate_id VARCHAR NOT NULL,
    is_eligible BOOLEAN NOT NULL,
    excluded_for_review BOOLEAN NOT NULL,
    batch_passed BOOLEAN NOT NULL,
    cgpa_passed BOOLEAN NOT NULL,
    location_passed BOOLEAN NOT NULL,
    availability_passed BOOLEAN NOT NULL,
    form_cgpa DOUBLE NOT NULL,
    resume_cgpa DOUBLE,
    effective_cgpa DOUBLE NOT NULL,
    missing_resume_cgpa BOOLEAN NOT NULL,
    prompt_injection_flagged BOOLEAN NOT NULL,
    rejection_reasons_json JSON NOT NULL,
    PRIMARY KEY (run_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS shortlist_candidates (
    run_id VARCHAR NOT NULL,
    rank INTEGER NOT NULL,
    candidate_id VARCHAR NOT NULL,
    effective_cgpa DOUBLE NOT NULL,
    batch INTEGER NOT NULL,
    city VARCHAR NOT NULL,
    available_from DATE NOT NULL,
    total_score DOUBLE NOT NULL,
    must_have_score DOUBLE NOT NULL,
    nice_to_have_score DOUBLE NOT NULL,
    sprint_score_normalized DOUBLE NOT NULL,
    sprint_used_cohort_median BOOLEAN NOT NULL,
    score_breakdown_json JSON NOT NULL,
    reasons_json JSON NOT NULL,
    prompt_injection_flagged BOOLEAN NOT NULL,
    PRIMARY KEY (run_id, rank),
    UNIQUE (run_id, candidate_id)
);

CREATE TABLE IF NOT EXISTS shortlist_evidence_references (
    run_id VARCHAR NOT NULL,
    candidate_id VARCHAR NOT NULL,
    ref_index INTEGER NOT NULL,
    reason_type VARCHAR NOT NULL,
    source_type VARCHAR NOT NULL,
    source_id VARCHAR NOT NULL,
    claim VARCHAR NOT NULL,
    section VARCHAR NOT NULL,
    start_char INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    quote VARCHAR NOT NULL,
    verified BOOLEAN NOT NULL,
    PRIMARY KEY (run_id, candidate_id, ref_index)
);

CREATE TABLE IF NOT EXISTS execution_traces (
    run_id VARCHAR PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL,
    requirement_id VARCHAR NOT NULL,
    status VARCHAR NOT NULL,
    steps_json JSON NOT NULL,
    tools_called_json JSON NOT NULL,
    candidates_considered INTEGER NOT NULL,
    candidates_eligible INTEGER NOT NULL,
    candidates_excluded_review INTEGER NOT NULL,
    candidates_shortlisted INTEGER NOT NULL,
    provider_name VARCHAR NOT NULL,
    model_name VARCHAR,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL,
    estimated_cost_usd DOUBLE NOT NULL,
    total_latency_ms DOUBLE NOT NULL,
    errors_json JSON NOT NULL
);
"""


def initialize_shortlist_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all Phase 3 tables idempotently without modifying earlier phases."""
    con.execute(SHORTLIST_SCHEMA_DDL)


def get_shortlist_table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Return exact row counts for all Phase 3 tables."""
    counts: dict[str, int] = {}
    for table in SHORTLIST_TABLES:
        row = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        counts[table] = int(row[0]) if row is not None else 0
    return counts


def _upsert_requirement(
    con: duckdb.DuckDBPyConnection,
    requirement: NormalizedRequirement,
) -> None:
    """Idempotently store one normalized requirement and its source clauses."""
    con.execute(
        """
        INSERT OR REPLACE INTO normalized_requirements (
            requirement_id, source_doc_id, doc_type, partner_name, role_title,
            must_have_skills_json, nice_to_have_skills_json, eligible_batches_json,
            min_cgpa, cgpa_policy, work_arrangement, work_location, start_date,
            other_constraints_json, contradictions_json, missing_critical_fields_json,
            needs_clarification, clarifying_question, unresolved_rule, source_sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [
            requirement.requirement_id,
            requirement.source_doc_id,
            requirement.doc_type,
            requirement.partner_name,
            requirement.role_title,
            json.dumps(requirement.must_have_skills),
            json.dumps(requirement.nice_to_have_skills),
            json.dumps(requirement.eligible_batches),
            requirement.min_cgpa,
            requirement.cgpa_policy,
            requirement.work_arrangement,
            requirement.work_location,
            requirement.start_date,
            json.dumps(requirement.other_constraints),
            json.dumps([c.model_dump(mode="json") for c in requirement.contradictions]),
            json.dumps(requirement.missing_critical_fields),
            requirement.needs_clarification,
            requirement.clarifying_question,
            requirement.unresolved_rule,
            requirement.source_sha256,
        ],
    )
    con.execute(
        "DELETE FROM requirement_source_clauses WHERE requirement_id = ?",
        [requirement.requirement_id],
    )
    clause_rows = [
        (
            requirement.requirement_id,
            idx,
            cl.field_name,
            cl.source_doc_id,
            cl.start_char,
            cl.end_char,
            cl.quote,
        )
        for idx, cl in enumerate(requirement.source_clauses)
    ]
    _executemany_if_nonempty(
        con,
        """
        INSERT INTO requirement_source_clauses (
            requirement_id, clause_index, field_name, source_doc_id,
            start_char, end_char, quote
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        clause_rows,
    )


def save_shortlist_run_transactional(
    db_path: Path,
    response: ShortlistResponse,
    trace: ExecutionTrace,
    *,
    _after_inserts_hook: Callable[[duckdb.DuckDBPyConnection], None] | None = None,
) -> dict[str, int]:
    """Persist a shortlist run, eligibility decisions, citations, and trace atomically.

    Idempotent by ``run_id``: re-saving the same ``run_id`` replaces that run's rows
    without creating duplicates or touching any other run or Phase 1/2 table.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        initialize_shortlist_schema(con)
        con.execute("BEGIN TRANSACTION")
        try:
            if response.normalized_requirement is not None:
                _upsert_requirement(con, response.normalized_requirement)

            run_id = response.run_id
            for table in (
                "eligibility_decisions",
                "shortlist_candidates",
                "shortlist_evidence_references",
            ):
                con.execute(f"DELETE FROM {table} WHERE run_id = ?", [run_id])

            con.execute(
                """
                INSERT OR REPLACE INTO shortlist_runs (
                    run_id, requirement_id, status, executed_at,
                    candidates_considered, candidates_eligible,
                    candidates_requiring_review, candidates_shortlisted,
                    clarifying_question, unresolved_rule, error_code, error_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    run_id,
                    response.requirement_id,
                    response.status,
                    trace.timestamp,
                    response.candidates_considered,
                    response.candidates_eligible,
                    response.candidates_requiring_review,
                    len(response.shortlist),
                    response.clarifying_question,
                    response.unresolved_rule,
                    response.error_code,
                    response.error_message,
                ],
            )

            decision_rows = [
                (
                    run_id,
                    d.candidate_id,
                    d.is_eligible,
                    d.excluded_for_review,
                    d.batch_passed,
                    d.cgpa_passed,
                    d.location_passed,
                    d.availability_passed,
                    d.form_cgpa,
                    d.resume_cgpa,
                    d.effective_cgpa,
                    d.missing_resume_cgpa,
                    d.prompt_injection_flagged,
                    json.dumps(d.rejection_reasons),
                )
                for d in sorted(response.eligibility_decisions, key=lambda x: x.candidate_id)
            ]
            _executemany_if_nonempty(
                con,
                """
                INSERT INTO eligibility_decisions (
                    run_id, candidate_id, is_eligible, excluded_for_review,
                    batch_passed, cgpa_passed, location_passed, availability_passed,
                    form_cgpa, resume_cgpa, effective_cgpa, missing_resume_cgpa,
                    prompt_injection_flagged, rejection_reasons_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                decision_rows,
            )

            cand_rows = [
                (
                    run_id,
                    rc.rank,
                    rc.candidate_id,
                    rc.effective_cgpa,
                    rc.batch,
                    rc.city,
                    rc.available_from,
                    rc.score_breakdown.total_score,
                    rc.score_breakdown.must_have_score,
                    rc.score_breakdown.nice_to_have_score,
                    rc.score_breakdown.sprint_score_normalized,
                    rc.score_breakdown.sprint_used_cohort_median,
                    json.dumps(rc.score_breakdown.model_dump(mode="json")),
                    json.dumps([r.model_dump(mode="json") for r in rc.reasons]),
                    rc.prompt_injection_flagged,
                )
                for rc in sorted(response.shortlist, key=lambda x: x.rank)
            ]
            _executemany_if_nonempty(
                con,
                """
                INSERT INTO shortlist_candidates (
                    run_id, rank, candidate_id, effective_cgpa, batch, city,
                    available_from, total_score, must_have_score, nice_to_have_score,
                    sprint_score_normalized, sprint_used_cohort_median,
                    score_breakdown_json, reasons_json, prompt_injection_flagged
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                cand_rows,
            )

            ref_rows: list[tuple[object, ...]] = []
            for rc in sorted(response.shortlist, key=lambda x: x.rank):
                ref_idx = 0
                for reason in rc.reasons:
                    for cit in reason.citations:
                        ref_rows.append(
                            (
                                run_id,
                                rc.candidate_id,
                                ref_idx,
                                reason.reason_type,
                                cit.source_type,
                                cit.source_id,
                                cit.claim,
                                cit.section,
                                cit.start_char,
                                cit.end_char,
                                cit.quote,
                                cit.verified,
                            )
                        )
                        ref_idx += 1

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO shortlist_evidence_references (
                    run_id, candidate_id, ref_index, reason_type, source_type,
                    source_id, claim, section, start_char, end_char, quote, verified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                ref_rows,
            )

            if _after_inserts_hook is not None:
                _after_inserts_hook(con)

            con.execute(
                """
                INSERT OR REPLACE INTO execution_traces (
                    run_id, timestamp, requirement_id, status, steps_json,
                    tools_called_json, candidates_considered, candidates_eligible,
                    candidates_excluded_review, candidates_shortlisted,
                    provider_name, model_name, prompt_tokens, completion_tokens,
                    total_tokens, estimated_cost_usd, total_latency_ms, errors_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    trace.run_id,
                    trace.timestamp,
                    trace.requirement_id,
                    trace.status,
                    json.dumps([s.model_dump(mode="json") for s in trace.steps]),
                    json.dumps(trace.tools_called),
                    trace.candidates_considered,
                    trace.candidates_eligible,
                    trace.candidates_excluded_review,
                    trace.candidates_shortlisted,
                    trace.provider_name,
                    trace.model_name,
                    trace.prompt_tokens,
                    trace.completion_tokens,
                    trace.total_tokens,
                    trace.estimated_cost_usd,
                    trace.total_latency_ms,
                    json.dumps(trace.errors),
                ],
            )
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

        return get_shortlist_table_counts(con)
    finally:
        con.close()
