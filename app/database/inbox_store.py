"""Phase 5 DuckDB tables for inbox triage results, drafts, handoffs, and traces.

All 4 tables are strictly additive and never modify or clear Phase 1–4 tables.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import duckdb

from app.database.duckdb_store import _executemany_if_nonempty
from app.models.inbox import InboxResult, InboxTrace

INBOX_TABLES = (
    "inbox_classifications",
    "inbox_reply_drafts",
    "inbox_human_handoffs",
    "inbox_execution_traces",
)

INBOX_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS inbox_classifications (
    message_id VARCHAR PRIMARY KEY,
    channel VARCHAR NOT NULL,
    from_type VARCHAR NOT NULL,
    category VARCHAR NOT NULL,
    confidence DOUBLE NOT NULL,
    confidence_is_heuristic BOOLEAN NOT NULL,
    handoff_required BOOLEAN NOT NULL,
    handoff_reason VARCHAR,
    is_mixed_request BOOLEAN NOT NULL,
    injection_detected BOOLEAN NOT NULL,
    matched_signals_json JSON NOT NULL,
    schema_version VARCHAR NOT NULL,
    trace_id VARCHAR NOT NULL,
    run_key VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_reply_drafts (
    message_id VARCHAR PRIMARY KEY,
    category VARCHAR NOT NULL,
    draft_text VARCHAR NOT NULL,
    safety_checks_passed BOOLEAN NOT NULL,
    blocked_reasons_json JSON NOT NULL,
    trace_id VARCHAR NOT NULL,
    run_key VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_human_handoffs (
    message_id VARCHAR PRIMARY KEY,
    category VARCHAR NOT NULL,
    handoff_reason VARCHAR NOT NULL,
    triggered_rules_json JSON NOT NULL,
    overrode_llm BOOLEAN NOT NULL,
    trace_id VARCHAR NOT NULL,
    run_key VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_execution_traces (
    trace_id VARCHAR PRIMARY KEY,
    message_id VARCHAR NOT NULL,
    timestamp TIMESTAMPTZ NOT NULL,
    steps_json JSON NOT NULL,
    tools_called_json JSON NOT NULL,
    provider_name VARCHAR NOT NULL,
    model_name VARCHAR,
    prompt_version VARCHAR,
    prompt_sha256 VARCHAR,
    llm_called BOOLEAN NOT NULL,
    llm_skipped_for_privacy BOOLEAN NOT NULL,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL,
    estimated_cost_usd DOUBLE NOT NULL,
    latency_ms DOUBLE NOT NULL,
    status VARCHAR NOT NULL,
    errors_json JSON NOT NULL
);
"""


def initialize_inbox_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all Phase 5 inbox tables idempotently."""
    con.execute(INBOX_SCHEMA_DDL)


def get_inbox_table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Return exact row counts for all Phase 5 inbox tables."""
    counts: dict[str, int] = {}
    for table in INBOX_TABLES:
        row = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
        counts[table] = int(row[0]) if row is not None else 0
    return counts


def save_inbox_results_transactional(
    db_path: Path,
    results: list[InboxResult],
    traces: list[InboxTrace],
    *,
    run_key: str,
    _after_inserts_hook: Callable[[duckdb.DuckDBPyConnection], None] | None = None,
) -> dict[str, int]:
    """Persist inbox triage results and traces atomically and idempotently.

    For each ``message_id`` being written, any stale draft or handoff row is removed
    inside the same transaction so re-classifying a message never leaves contradictory
    draft+handoff entries behind.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    try:
        initialize_inbox_schema(con)
        con.execute("BEGIN TRANSACTION")
        try:
            sorted_results = sorted(results, key=lambda r: r.message_id)
            msg_ids = [r.message_id for r in sorted_results]
            if msg_ids:
                placeholders = ", ".join(["?"] * len(msg_ids))
                for table in (
                    "inbox_classifications",
                    "inbox_reply_drafts",
                    "inbox_human_handoffs",
                ):
                    con.execute(f"DELETE FROM {table} WHERE message_id IN ({placeholders})", msg_ids)

            class_rows = [
                (
                    r.message_id,
                    r.channel,
                    r.from_type,
                    r.category,
                    r.confidence,
                    r.classification.confidence_is_heuristic,
                    r.handoff_required,
                    r.handoff_reason,
                    r.classification.is_mixed_request,
                    r.classification.injection_detected,
                    json.dumps(r.classification.matched_signals),
                    r.schema_version,
                    r.trace_id,
                    run_key,
                )
                for r in sorted_results
            ]
            draft_rows = [
                (
                    r.message_id,
                    r.category,
                    r.reply_draft,
                    r.draft_detail.safety_checks_passed if r.draft_detail else True,
                    json.dumps(r.draft_detail.blocked_reasons if r.draft_detail else []),
                    r.trace_id,
                    run_key,
                )
                for r in sorted_results
                if r.reply_draft is not None
            ]
            handoff_rows = [
                (
                    r.message_id,
                    r.category,
                    r.handoff_reason or "Escalated to human review.",
                    json.dumps(r.handoff.triggered_rules),
                    r.handoff.overrode_llm,
                    r.trace_id,
                    run_key,
                )
                for r in sorted_results
                if r.handoff_required
            ]

            _executemany_if_nonempty(
                con,
                """
                INSERT INTO inbox_classifications (
                    message_id, channel, from_type, category, confidence,
                    confidence_is_heuristic, handoff_required, handoff_reason,
                    is_mixed_request, injection_detected, matched_signals_json,
                    schema_version, trace_id, run_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                class_rows,
            )
            _executemany_if_nonempty(
                con,
                """
                INSERT INTO inbox_reply_drafts (
                    message_id, category, draft_text, safety_checks_passed,
                    blocked_reasons_json, trace_id, run_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                draft_rows,
            )
            _executemany_if_nonempty(
                con,
                """
                INSERT INTO inbox_human_handoffs (
                    message_id, category, handoff_reason, triggered_rules_json,
                    overrode_llm, trace_id, run_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                handoff_rows,
            )

            for trace in sorted(traces, key=lambda t: t.trace_id):
                con.execute(
                    """
                    INSERT OR REPLACE INTO inbox_execution_traces (
                        trace_id, message_id, timestamp, steps_json, tools_called_json,
                        provider_name, model_name, prompt_version, prompt_sha256,
                        llm_called, llm_skipped_for_privacy, prompt_tokens,
                        completion_tokens, total_tokens, estimated_cost_usd,
                        latency_ms, status, errors_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        trace.trace_id,
                        trace.message_id,
                        trace.timestamp,
                        json.dumps([s.model_dump(mode="json") for s in trace.steps]),
                        json.dumps(trace.tools_called),
                        trace.provider_name,
                        trace.model_name,
                        trace.prompt_version,
                        trace.prompt_sha256,
                        trace.llm_called,
                        trace.llm_skipped_for_privacy,
                        trace.prompt_tokens,
                        trace.completion_tokens,
                        trace.total_tokens,
                        trace.estimated_cost_usd,
                        trace.latency_ms,
                        trace.status,
                        json.dumps(trace.errors),
                    ],
                )

            if _after_inserts_hook is not None:
                _after_inserts_hook(con)

            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise

        return get_inbox_table_counts(con)
    finally:
        con.close()
