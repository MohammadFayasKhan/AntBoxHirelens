"""Zero-PII, zero-secret telemetry recorder for LLM provider calls and fallbacks."""

from __future__ import annotations

import json
import threading
import uuid
from collections import deque
from pathlib import Path
from typing import Any

import duckdb

from app.services.llm.schemas import ProviderTelemetryRecord

MAX_MEMORY_EVENTS = 500


class TelemetryRecorder:
    """Records provider latency, token usage, fallback events, and error categories.

    Events are kept in a bounded ring buffer for fast health/dashboard reads and
    optionally appended to DuckDB ``ai_provider_telemetry`` when a database path
    is configured. Prompts, candidate text, and API keys are never stored here.
    """

    def __init__(self, db_path: Path | None = None, max_events: int = MAX_MEMORY_EVENTS) -> None:
        self._db_path = db_path
        self._lock = threading.Lock()
        self._events: deque[ProviderTelemetryRecord] = deque(maxlen=max_events)

    def record(self, event: ProviderTelemetryRecord) -> None:
        """Store one telemetry record in memory and best-effort persist to DuckDB."""
        with self._lock:
            self._events.appendleft(event)

        if self._db_path is None or not self._db_path.exists():
            return

        con: duckdb.DuckDBPyConnection | None = None
        try:
            con = duckdb.connect(str(self._db_path))
            con.execute(
                """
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
                )
                """
            )
            con.execute(
                """
                INSERT OR REPLACE INTO ai_provider_telemetry (
                    event_id, timestamp, correlation_id, task, provider_mode,
                    provider_used, model_used, is_fallback, fallback_reason,
                    error_category, error_message, prompt_tokens, completion_tokens,
                    total_tokens, estimated_cost_usd, latency_ms, attempts_count, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    event.event_id,
                    event.timestamp,
                    event.correlation_id,
                    event.task,
                    event.provider_mode,
                    event.provider_used,
                    event.model_used,
                    event.is_fallback,
                    event.fallback_reason,
                    event.error_category,
                    event.error_message,
                    event.prompt_tokens,
                    event.completion_tokens,
                    event.total_tokens,
                    event.estimated_cost_usd,
                    event.latency_ms,
                    event.attempts_count,
                    event.status,
                ],
            )
        except duckdb.Error:
            # Telemetry persistence must never break core request handling.
            return
        finally:
            if con is not None:
                con.close()

    def recent_events(self, limit: int = 100) -> list[ProviderTelemetryRecord]:
        """Return recent telemetry events, preferring DuckDB if populated."""
        bounded = max(1, min(limit, 500))
        if self._db_path is not None and self._db_path.exists():
            con: duckdb.DuckDBPyConnection | None = None
            try:
                con = duckdb.connect(str(self._db_path), read_only=True)
                tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
                if "ai_provider_telemetry" in tables:
                    rows = con.execute(
                        """
                        SELECT event_id, timestamp, correlation_id, task, provider_mode,
                               provider_used, model_used, is_fallback, fallback_reason,
                               error_category, error_message, prompt_tokens,
                               completion_tokens, total_tokens, estimated_cost_usd,
                               latency_ms, attempts_count, status
                        FROM ai_provider_telemetry
                        ORDER BY timestamp DESC
                        LIMIT ?
                        """,
                        [bounded],
                    ).fetchall()
                    return [
                        ProviderTelemetryRecord(
                            event_id=str(r[0]),
                            timestamp=r[1],
                            correlation_id=r[2],
                            task=r[3],
                            provider_mode=r[4],
                            provider_used=r[5],
                            model_used=r[6],
                            is_fallback=bool(r[7]),
                            fallback_reason=r[8],
                            error_category=r[9],
                            error_message=r[10],
                            prompt_tokens=int(r[11]),
                            completion_tokens=int(r[12]),
                            total_tokens=int(r[13]),
                            estimated_cost_usd=float(r[14]),
                            latency_ms=float(r[15]),
                            attempts_count=int(r[16]),
                            status=r[17],
                        )
                        for r in rows
                    ]
            except duckdb.Error:
                pass
            finally:
                if con is not None:
                    con.close()

        with self._lock:
            return list(self._events)[:bounded]

    def summary(self, limit: int = 200) -> dict[str, Any]:
        """Compute aggregate usage, cost, fallback count, and error counts."""
        events = self.recent_events(limit=limit)
        by_provider: dict[str, dict[str, Any]] = {}
        fallback_events = 0
        error_counts: dict[str, int] = {}
        total_prompt = 0
        total_completion = 0
        total_cost = 0.0

        for ev in events:
            bucket = by_provider.setdefault(
                ev.provider_used,
                {
                    "calls": 0,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "total_tokens": 0,
                    "estimated_cost_usd": 0.0,
                    "fallbacks": 0,
                    "errors": 0,
                    "avg_latency_ms": 0.0,
                    "_latency_sum": 0.0,
                },
            )
            bucket["calls"] += 1
            bucket["prompt_tokens"] += ev.prompt_tokens
            bucket["completion_tokens"] += ev.completion_tokens
            bucket["total_tokens"] += ev.total_tokens
            bucket["estimated_cost_usd"] = round(
                bucket["estimated_cost_usd"] + ev.estimated_cost_usd, 8
            )
            bucket["_latency_sum"] += ev.latency_ms
            if ev.is_fallback:
                bucket["fallbacks"] += 1
                fallback_events += 1
            if ev.status == "failed" or ev.error_category is not None:
                bucket["errors"] += 1
            if ev.error_category:
                error_counts[ev.error_category] = error_counts.get(ev.error_category, 0) + 1
            total_prompt += ev.prompt_tokens
            total_completion += ev.completion_tokens
            total_cost += ev.estimated_cost_usd

        for bucket in by_provider.values():
            calls = max(1, bucket["calls"])
            bucket["avg_latency_ms"] = round(bucket.pop("_latency_sum") / calls, 3)

        return {
            "total_events": len(events),
            "fallback_events": fallback_events,
            "prompt_tokens": total_prompt,
            "completion_tokens": total_completion,
            "total_tokens": total_prompt + total_completion,
            "estimated_cost_usd": round(total_cost, 8),
            "by_provider": by_provider,
            "error_counts": error_counts,
            "recent_events": [json.loads(ev.model_dump_json()) for ev in events[:50]],
        }


def make_telemetry_event_id() -> str:
    """Return a short unique event ID safe for logs and UI tables."""
    return f"LLM-{uuid.uuid4().hex[:12].upper()}"
