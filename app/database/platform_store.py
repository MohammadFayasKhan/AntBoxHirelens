"""Strictly additive DuckDB tables for auth, human review, draft edits, telemetry, and audit.

None of the 26 existing Phase 1–5 tables are modified, dropped, or cleared here.
Human review decisions are append-only so original registration and resume-extracted
evidence remain permanently traceable.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

PLATFORM_TABLES = (
    "users",
    "auth_sessions",
    "human_review_decisions",
    "inbox_draft_edits",
    "inbox_review_status",
    "ai_provider_telemetry",
    "runtime_settings",
    "audit_logs",
)

PLATFORM_SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS users (
    user_id VARCHAR PRIMARY KEY,
    email VARCHAR UNIQUE NOT NULL,
    display_name VARCHAR NOT NULL,
    role VARCHAR NOT NULL,
    password_hash VARCHAR NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token_id VARCHAR PRIMARY KEY,
    user_id VARCHAR NOT NULL,
    issued_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked BOOLEAN NOT NULL DEFAULT FALSE
);

CREATE TABLE IF NOT EXISTS human_review_decisions (
    decision_id VARCHAR PRIMARY KEY,
    candidate_id VARCHAR NOT NULL,
    reviewer_id VARCHAR NOT NULL,
    reviewer_email VARCHAR NOT NULL,
    reviewer_role VARCHAR NOT NULL,
    decision VARCHAR NOT NULL,
    explanation VARCHAR NOT NULL,
    confirmed_cgpa DOUBLE,
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_draft_edits (
    edit_id VARCHAR PRIMARY KEY,
    message_id VARCHAR NOT NULL,
    draft_text VARCHAR NOT NULL,
    safety_checks_passed BOOLEAN NOT NULL,
    blocked_reasons_json JSON NOT NULL,
    edited_by VARCHAR NOT NULL,
    edited_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS inbox_review_status (
    message_id VARCHAR PRIMARY KEY,
    reviewed BOOLEAN NOT NULL,
    reviewed_by VARCHAR NOT NULL,
    reviewed_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS ai_provider_telemetry (
    event_id VARCHAR PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL,
    correlation_id VARCHAR,
    task VARCHAR NOT NULL,
    provider_mode VARCHAR NOT NULL,
    provider_used VARCHAR NOT NULL,
    model_used VARCHAR NOT NULL,
    is_fallback BOOLEAN NOT NULL,
    fallback_reason VARCHAR,
    error_category VARCHAR,
    error_message VARCHAR,
    prompt_tokens INTEGER NOT NULL,
    completion_tokens INTEGER NOT NULL,
    total_tokens INTEGER NOT NULL,
    estimated_cost_usd DOUBLE NOT NULL,
    latency_ms DOUBLE NOT NULL,
    attempts_count INTEGER NOT NULL,
    status VARCHAR NOT NULL
);

CREATE TABLE IF NOT EXISTS runtime_settings (
    setting_key VARCHAR PRIMARY KEY,
    setting_value_json JSON NOT NULL,
    updated_by VARCHAR NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    audit_id VARCHAR PRIMARY KEY,
    timestamp TIMESTAMPTZ NOT NULL,
    correlation_id VARCHAR,
    actor_email VARCHAR NOT NULL,
    actor_role VARCHAR NOT NULL,
    action VARCHAR NOT NULL,
    resource_type VARCHAR NOT NULL,
    resource_id VARCHAR,
    outcome VARCHAR NOT NULL,
    details_json JSON NOT NULL
);
"""


def initialize_platform_schema(con: duckdb.DuckDBPyConnection) -> None:
    """Create all platform tables idempotently without touching Phase 1–5 tables."""
    con.execute(PLATFORM_SCHEMA_DDL)


def ensure_platform_tables(db_path: Path) -> None:
    """Ensure platform tables exist when a database file is present."""
    if not db_path.exists():
        return
    con = duckdb.connect(str(db_path))
    try:
        initialize_platform_schema(con)
    finally:
        con.close()


def append_audit_log(
    db_path: Path,
    *,
    actor_email: str,
    actor_role: str,
    action: str,
    resource_type: str,
    resource_id: str | None = None,
    outcome: str = "ok",
    correlation_id: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append a zero-secret, zero-PII operational audit event."""
    if not db_path.exists():
        return
    con = duckdb.connect(str(db_path))
    try:
        initialize_platform_schema(con)
        con.execute(
            """
            INSERT INTO audit_logs (
                audit_id, timestamp, correlation_id, actor_email, actor_role,
                action, resource_type, resource_id, outcome, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                f"AUD-{uuid.uuid4().hex[:12].upper()}",
                datetime.now(UTC),
                correlation_id,
                actor_email,
                actor_role,
                action,
                resource_type,
                resource_id,
                outcome,
                json.dumps(details or {}),
            ],
        )
    finally:
        con.close()


def save_runtime_ai_settings(
    db_path: Path,
    settings_payload: dict[str, Any],
    *,
    updated_by: str,
) -> None:
    """Persist non-secret AI routing settings (API keys are never stored in DuckDB)."""
    forbidden_keys = {"gemini_api_key", "groq_api_key", "llm_api_key", "api_key", "secret"}
    safe_payload = {k: v for k, v in settings_payload.items() if k.lower() not in forbidden_keys}
    con = duckdb.connect(str(db_path))
    try:
        initialize_platform_schema(con)
        con.execute(
            """
            INSERT OR REPLACE INTO runtime_settings (
                setting_key, setting_value_json, updated_by, updated_at
            ) VALUES (?, ?, ?, ?)
            """,
            ["ai_provider_config", json.dumps(safe_payload), updated_by, datetime.now(UTC)],
        )
    finally:
        con.close()


def load_runtime_ai_settings(db_path: Path) -> dict[str, Any] | None:
    """Load persisted non-secret AI routing overrides, if any."""
    if not db_path.exists():
        return None
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        if "runtime_settings" not in tables:
            return None
        row = con.execute(
            "SELECT setting_value_json FROM runtime_settings WHERE setting_key = 'ai_provider_config'"
        ).fetchone()
        if row is None or row[0] is None:
            return None
        return json.loads(row[0]) if isinstance(row[0], str) else dict(row[0])
    finally:
        con.close()


def get_platform_table_counts(con: duckdb.DuckDBPyConnection) -> dict[str, int]:
    """Return exact row counts for platform tables present in DuckDB."""
    tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
    counts: dict[str, int] = {}
    for tbl in PLATFORM_TABLES:
        if tbl in tables:
            row = con.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()
            counts[tbl] = int(row[0]) if row is not None else 0
    return counts
