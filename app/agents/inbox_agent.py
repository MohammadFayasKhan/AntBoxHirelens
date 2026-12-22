"""Orchestration service for the safe, privacy-preserving P1 Inbox Triage Agent."""

from __future__ import annotations

import hashlib
import time
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from app.config import Settings
from app.database.inbox_store import save_inbox_results_transactional
from app.models.inbox import (
    INBOX_SCHEMA_VERSION,
    MANDATORY_HANDOFF_CATEGORIES,
    HandoffDecision,
    InboxClassification,
    InboxMessage,
    InboxResult,
    InboxTrace,
    ReplyDraft,
)
from app.models.shortlist import TraceStep
from app.services.inbox_llm import (
    BaseInboxLLMClient,
    create_inbox_llm_client,
    load_inbox_prompt,
    prepare_pii_minimized_inbox_text,
)
from app.services.inbox_policy import (
    StudentIdentityIndex,
    generate_safe_reply_draft,
    run_deterministic_triage,
    validate_reply_safety,
)


class MessageNotFoundError(LookupError):
    """Raised when a requested ``message_id`` is absent from DuckDB ``inbox_messages``."""


def load_student_identity_index(db_path: Path) -> StudentIdentityIndex | None:
    """Load registered student names locally for cross-student mention checks."""
    if not db_path.exists():
        return None
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        if "candidates" not in tables:
            return None
        rows = con.execute("SELECT candidate_id, name FROM candidates").fetchall()
    finally:
        con.close()

    by_id: dict[str, str] = {}
    groups: dict[str, set[str]] = defaultdict(set)
    for cid, name in rows:
        lower = str(name).strip().lower()
        by_id[str(cid)] = lower
        if len(lower) >= 5:
            groups[lower].add(str(cid))
    return StudentIdentityIndex(
        candidate_names_lower=by_id,
        name_to_ids={k: frozenset(v) for k, v in groups.items()},
    )


class InboxAgent:
    """Deterministic-first inbox triage agent with mandatory human-handoff overrides."""

    def __init__(
        self,
        *,
        db_path: Path,
        prompts_dir: Path,
        settings: Settings | None = None,
        llm_client: BaseInboxLLMClient | None = None,
        identity_index: StudentIdentityIndex | None = None,
    ) -> None:
        self._db_path = db_path
        self._settings = settings if settings is not None else Settings()
        self._llm_client = (
            llm_client if llm_client is not None else create_inbox_llm_client(self._settings)
        )
        self._prompt_version, self._prompt_text, self._prompt_sha256 = load_inbox_prompt(
            prompts_dir
        )
        self._identity_index = (
            identity_index
            if identity_index is not None
            else load_student_identity_index(db_path)
        )

    def _run_key(self) -> str:
        payload = (
            f"{INBOX_SCHEMA_VERSION}|{self._llm_client.provider_name}|"
            f"{self._llm_client.model_name}|{self._prompt_sha256}"
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _load_messages_from_db(
        self,
        *,
        message_ids: list[str] | None = None,
        limit: int = 120,
    ) -> list[InboxMessage]:
        con = duckdb.connect(str(self._db_path), read_only=True)
        try:
            if message_ids is not None:
                if not message_ids:
                    return []
                placeholders = ", ".join(["?"] * len(message_ids))
                rows = con.execute(
                    f"""
                    SELECT message_id, channel, from_type, from_id, received_at, subject, body
                    FROM inbox_messages
                    WHERE message_id IN ({placeholders})
                    ORDER BY message_id ASC
                    """,
                    message_ids,
                ).fetchall()
            else:
                rows = con.execute(
                    """
                    SELECT message_id, channel, from_type, from_id, received_at, subject, body
                    FROM inbox_messages
                    ORDER BY message_id ASC
                    LIMIT ?
                    """,
                    [limit],
                ).fetchall()
        finally:
            con.close()

        return [
            InboxMessage(
                message_id=str(r[0]),
                channel=str(r[1]),  # type: ignore[arg-type]
                from_type=str(r[2]),  # type: ignore[arg-type]
                from_id=str(r[3]),
                received_at=r[4],
                subject=str(r[5] or ""),
                body=str(r[6]),
            )
            for r in rows
        ]

    def _triage_one(self, message: InboxMessage) -> tuple[InboxResult, InboxTrace]:
        start = time.perf_counter()
        timestamp = datetime.now(UTC)
        trace_id = f"INB-{message.message_id}"
        steps: list[TraceStep] = []
        tools_called: list[str] = []
        errors: list[str] = []

        # Step 1: Deterministic high-risk policy check (always runs locally first).
        t0 = time.perf_counter()
        det = run_deterministic_triage(message, self._identity_index)
        tools_called.append("inbox_policy.run_deterministic_triage")
        steps.append(
            TraceStep(
                step_name="deterministic_risk_triage",
                tool_or_service="inbox_policy.run_deterministic_triage",
                status="ok",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                details={
                    "category": det.category,
                    "is_sensitive": det.is_sensitive,
                    "handoff_required": det.handoff_required,
                    "is_mixed_request": det.is_mixed_request,
                    "injection_detected": det.injection_detected,
                },
            )
        )

        # Sensitive / personal / medical / complaint / negotiation / injection messages
        # NEVER leave the machine to an external LLM API and never receive auto-replies.
        if det.handoff_required or det.is_sensitive:
            steps.append(
                TraceStep(
                    step_name="privacy_gate_skip_llm",
                    tool_or_service="inbox_agent.privacy_gate",
                    status="skipped",
                    latency_ms=0.0,
                    details={"reason": "sensitive_or_mandatory_handoff"},
                )
            )
            handoff = HandoffDecision(
                handoff_required=True,
                handoff_reason=det.handoff_reason or "Mandatory human handoff rule triggered.",
                triggered_rules=det.triggered_rules,
                overrode_llm=False,
            )
            classification = InboxClassification(
                category=det.category,
                confidence=det.confidence,
                confidence_is_heuristic=True,
                matched_signals=det.matched_signals,
                is_mixed_request=det.is_mixed_request,
                injection_detected=det.injection_detected,
            )
            result = InboxResult(
                message_id=message.message_id,
                category=det.category,
                confidence=det.confidence,
                reply_draft=None,
                handoff_required=True,
                handoff_reason=handoff.handoff_reason,
                channel=message.channel,
                from_type=message.from_type,
                classification=classification,
                handoff=handoff,
                draft_detail=None,
                trace_id=trace_id,
            )
            trace = InboxTrace(
                trace_id=trace_id,
                message_id=message.message_id,
                timestamp=timestamp,
                steps=steps,
                tools_called=tools_called,
                provider_name="deterministic_policy",
                model_name=None,
                prompt_version=self._prompt_version,
                prompt_sha256=self._prompt_sha256,
                llm_called=False,
                llm_skipped_for_privacy=True,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                latency_ms=round((time.perf_counter() - start) * 1000.0, 3),
                status="completed",
                errors=errors,
            )
            return result, trace

        # Step 2: Routine non-sensitive message -> PII-minimized call to swappable provider.
        t0 = time.perf_counter()
        redacted = prepare_pii_minimized_inbox_text(message, self._identity_index)
        llm_payload = self._llm_client.classify(redacted, message, self._prompt_text)
        llm_called = self._llm_client.provider_name != "mock"
        tools_called.append(f"inbox_llm.{self._llm_client.provider_name}")
        steps.append(
            TraceStep(
                step_name="classify_routine_message",
                tool_or_service=f"inbox_llm.{self._llm_client.provider_name}",
                status="ok",
                latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                details={
                    "provider": self._llm_client.provider_name,
                    "llm_category": llm_payload.category,
                    "llm_handoff": llm_payload.handoff_required,
                },
            )
        )

        # Enforce mandatory-handoff override even if a provider tries to auto-reply.
        overrode_llm = False
        final_category = llm_payload.category
        final_conf = llm_payload.confidence
        final_handoff = llm_payload.handoff_required
        final_reason = llm_payload.handoff_reason
        triggered_rules: list[str] = []

        if final_category in MANDATORY_HANDOFF_CATEGORIES:
            if not final_handoff or llm_payload.reply_draft is not None:
                overrode_llm = True
            final_handoff = True
            final_reason = final_reason or (
                f"Mandatory human handoff override enforced for category '{final_category}'."
            )
            triggered_rules.append("mandatory_category_override")

        draft_detail: ReplyDraft | None = None
        reply_text: str | None = None

        if not final_handoff:
            candidate_text = llm_payload.reply_draft
            if not candidate_text or not candidate_text.strip():
                draft_detail = generate_safe_reply_draft(
                    message, final_category, self._identity_index
                )
            else:
                safe_ok, blocked = validate_reply_safety(
                    candidate_text,
                    identity_index=self._identity_index,
                    sender_id=message.from_id,
                )
                draft_detail = ReplyDraft(
                    text=candidate_text.strip(),
                    safety_checks_passed=safe_ok,
                    blocked_reasons=blocked,
                )

            tools_called.append("inbox_policy.validate_reply_safety")
            steps.append(
                TraceStep(
                    step_name="validate_reply_safety",
                    tool_or_service="inbox_policy.validate_reply_safety",
                    status="ok" if draft_detail.safety_checks_passed else "failed",
                    latency_ms=0.0,
                    details={
                        "safety_passed": draft_detail.safety_checks_passed,
                        "blocked_reasons": draft_detail.blocked_reasons,
                    },
                )
            )

            if not draft_detail.safety_checks_passed:
                # Never emit an unsafe draft; escalate to a human reviewer instead.
                overrode_llm = True
                final_handoff = True
                final_reason = (
                    "Automated draft blocked by safety policy "
                    f"({', '.join(draft_detail.blocked_reasons)}); routed to human review."
                )
                triggered_rules.append("unsafe_reply_blocked")
                draft_detail = None
                reply_text = None
            else:
                reply_text = draft_detail.text

        handoff = HandoffDecision(
            handoff_required=final_handoff,
            handoff_reason=final_reason if final_handoff else None,
            triggered_rules=triggered_rules,
            overrode_llm=overrode_llm,
        )
        classification = InboxClassification(
            category=final_category,
            confidence=final_conf,
            confidence_is_heuristic=True,
            matched_signals=det.matched_signals,
            is_mixed_request=det.is_mixed_request,
            injection_detected=det.injection_detected,
        )
        result = InboxResult(
            message_id=message.message_id,
            category=final_category,
            confidence=final_conf,
            reply_draft=reply_text,
            handoff_required=final_handoff,
            handoff_reason=handoff.handoff_reason,
            channel=message.channel,
            from_type=message.from_type,
            classification=classification,
            handoff=handoff,
            draft_detail=draft_detail,
            trace_id=trace_id,
        )
        trace = InboxTrace(
            trace_id=trace_id,
            message_id=message.message_id,
            timestamp=timestamp,
            steps=steps,
            tools_called=tools_called,
            provider_name=self._llm_client.provider_name,
            model_name=self._llm_client.model_name if llm_called else None,
            prompt_version=self._prompt_version,
            prompt_sha256=self._prompt_sha256,
            llm_called=llm_called,
            llm_skipped_for_privacy=False,
            prompt_tokens=0,
            completion_tokens=0,
            total_tokens=0,
            estimated_cost_usd=0.0,
            latency_ms=round((time.perf_counter() - start) * 1000.0, 3),
            status="completed",
            errors=errors,
        )
        return result, trace

    def triage_message(
        self,
        message: InboxMessage,
        *,
        persist: bool = True,
    ) -> tuple[InboxResult, InboxTrace]:
        """Classify a single ``InboxMessage`` and optionally persist to DuckDB."""
        result, trace = self._triage_one(message)
        if persist:
            save_inbox_results_transactional(
                self._db_path, [result], [trace], run_key=self._run_key()
            )
        return result, trace

    def triage_by_id(
        self,
        message_id: str,
        *,
        persist: bool = True,
    ) -> tuple[InboxResult, InboxTrace]:
        """Load one stored message from DuckDB by ID and triage it."""
        clean_id = message_id.strip()
        loaded = self._load_messages_from_db(message_ids=[clean_id])
        if not loaded:
            raise MessageNotFoundError(f"Unknown message_id: {clean_id}")
        return self.triage_message(loaded[0], persist=persist)

    def triage_batch(
        self,
        messages: list[InboxMessage] | None = None,
        *,
        message_ids: list[str] | None = None,
        limit: int = 120,
        persist: bool = True,
    ) -> tuple[list[InboxResult], list[InboxTrace]]:
        """Triage a batch of messages (inline or loaded from DuckDB) atomically."""
        if messages is not None:
            targets = messages[:limit]
        else:
            targets = self._load_messages_from_db(message_ids=message_ids, limit=limit)
            if message_ids is not None and len(targets) != len(set(message_ids)):
                found = {m.message_id for m in targets}
                missing = sorted(set(message_ids) - found)
                raise MessageNotFoundError(f"Unknown message_id(s): {', '.join(missing)}")

        results: list[InboxResult] = []
        traces: list[InboxTrace] = []
        for msg in targets:
            res, tr = self._triage_one(msg)
            results.append(res)
            traces.append(tr)

        if persist and results:
            save_inbox_results_transactional(
                self._db_path, results, traces, run_key=self._run_key()
            )
        return results, traces
