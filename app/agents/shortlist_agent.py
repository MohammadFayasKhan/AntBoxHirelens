"""Orchestrator for the deterministic, evidence-grounded Shortlist Agent.

Execution order matches the assignment rules strictly:
1. Load partner requirement (from DuckDB or inline text).
2. Normalize and validate its rules deterministically.
3. Detect contradictions and missing critical information.
4. Stop and return ``clarification_required`` with ONE question if unresolved.
5. Otherwise run hard SQL eligibility BEFORE any ranking or LLM step.
6. Exclude profiles routed to the Phase 2 human review queue.
7. Rank eligible candidates deterministically with configured weights.
8. Independently validate every resume and sprint citation on disk/DB.
9. Construct the typed ``ShortlistResponse``.
10. Persist the run, decisions, citations, and zero-PII ``ExecutionTrace``.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from app.database.shortlist_store import save_shortlist_run_transactional
from app.models.shortlist import (
    ExecutionTrace,
    NormalizedRequirement,
    ShortlistRequest,
    ShortlistResponse,
    TraceStep,
)
from app.services.eligibility import EligibilityConfig, evaluate_hard_eligibility
from app.services.groundedness import validate_shortlist_groundedness
from app.services.ranking import RankingConfig, rank_eligible_candidates
from app.services.requirements import parse_requirement_document


class RequirementNotFoundError(LookupError):
    """Raised when a requested ``requirement_id`` does not exist in DuckDB."""


class ShortlistAgent:
    """Offline-capable, deterministic shortlist orchestration service."""

    def __init__(
        self,
        *,
        db_path: Path,
        data_dir: Path,
        eligibility_config: EligibilityConfig | None = None,
        ranking_config: RankingConfig | None = None,
    ) -> None:
        self._db_path = db_path
        self._data_dir = data_dir
        self._eligibility_config = eligibility_config or EligibilityConfig()
        self._ranking_config = ranking_config or RankingConfig()

    def _load_requirement_source(
        self,
        con: duckdb.DuckDBPyConnection,
        request: ShortlistRequest,
    ) -> tuple[str, str, str, str]:
        """Return ``(requirement_id, source_doc_id, doc_type, raw_text)``."""
        if request.requirement_id is not None:
            req_id = request.requirement_id.strip().upper()
            row = con.execute(
                """
                SELECT requirement_id, filename, doc_type, raw_text
                FROM requirement_documents
                WHERE requirement_id = ?
                """,
                [req_id],
            ).fetchone()
            if row is None:
                raise RequirementNotFoundError(f"Unknown requirement_id: {req_id}")
            return str(row[0]), str(row[1]), str(row[2]), str(row[3])

        raw_text = (request.requirement_text or "").strip()
        digest = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:8].upper()
        req_id = f"INLINE-{digest}"
        return req_id, req_id, "inline", raw_text

    def run(
        self,
        request: ShortlistRequest,
        *,
        run_id: str | None = None,
    ) -> tuple[ShortlistResponse, ExecutionTrace]:
        """Execute one shortlist run and persist its complete trace to DuckDB."""
        overall_start = time.perf_counter()
        resolved_run_id = run_id if run_id is not None else f"RUN-{uuid.uuid4().hex[:12].upper()}"
        req_id_for_trace = (
            request.requirement_id.strip().upper() if request.requirement_id else "INLINE"
        )
        timestamp = datetime.now(UTC)

        steps: list[TraceStep] = []
        tools_called: list[str] = []
        errors: list[str] = []
        normalized: NormalizedRequirement | None = None

        candidates_considered = 0
        candidates_eligible = 0
        candidates_excluded_review = 0

        try:
            con = duckdb.connect(str(self._db_path), read_only=True)
            try:
                # Step 1: Load partner requirement.
                t0 = time.perf_counter()
                req_id, source_doc_id, doc_type, raw_text = self._load_requirement_source(
                    con, request
                )
                req_id_for_trace = req_id
                tools_called.append("duckdb.load_requirement")
                steps.append(
                    TraceStep(
                        step_name="load_requirement",
                        tool_or_service="duckdb.load_requirement",
                        status="ok",
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        details={"doc_type": doc_type, "source_doc_id": source_doc_id},
                    )
                )

                # Step 2 & 3: Normalize rules and detect contradictions / missing info.
                t0 = time.perf_counter()
                normalized = parse_requirement_document(
                    requirement_id=req_id,
                    raw_text=raw_text,
                    doc_type=doc_type,  # type: ignore[arg-type]
                    source_doc_id=source_doc_id,
                )
                tools_called.append("requirements.parse_and_validate")
                steps.append(
                    TraceStep(
                        step_name="normalize_and_validate_requirement",
                        tool_or_service="requirements.parse_and_validate",
                        status="clarification_required" if normalized.needs_clarification else "ok",
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        details={
                            "contradictions_count": len(normalized.contradictions),
                            "missing_critical_fields": normalized.missing_critical_fields,
                            "needs_clarification": normalized.needs_clarification,
                        },
                    )
                )

                # Step 4: Stop and ask exactly ONE question if unresolved.
                # Close the read-only connection before opening a read-write connection to persist.
                if normalized.needs_clarification:
                    con.close()
                    response = ShortlistResponse(
                        status="clarification_required",
                        run_id=resolved_run_id,
                        trace_id=resolved_run_id,
                        requirement_id=req_id,
                        normalized_requirement=normalized,
                        clarifying_question=normalized.clarifying_question,
                        unresolved_rule=normalized.unresolved_rule,
                        contradictions=normalized.contradictions,
                        missing_critical_fields=normalized.missing_critical_fields,
                    )
                    trace = ExecutionTrace(
                        run_id=resolved_run_id,
                        timestamp=timestamp,
                        requirement_id=req_id,
                        status="clarification_required",
                        steps=steps,
                        tools_called=tools_called,
                        provider_name="deterministic_offline",
                        model_name=None,
                        prompt_tokens=0,
                        completion_tokens=0,
                        total_tokens=0,
                        estimated_cost_usd=0.0,
                        total_latency_ms=round((time.perf_counter() - overall_start) * 1000.0, 3),
                        errors=[],
                    )
                    save_shortlist_run_transactional(self._db_path, response, trace)
                    return response, trace

                # Step 5 & 6: Hard SQL eligibility filter + human review exclusion.
                t0 = time.perf_counter()
                eligible_ids, decisions = evaluate_hard_eligibility(
                    con, normalized, self._eligibility_config
                )
                candidates_considered = len(decisions)
                candidates_eligible = len(eligible_ids)
                candidates_excluded_review = sum(1 for d in decisions if d.excluded_for_review)
                tools_called.append("eligibility.evaluate_hard_eligibility")
                steps.append(
                    TraceStep(
                        step_name="hard_eligibility_filter",
                        tool_or_service="eligibility.evaluate_hard_eligibility",
                        status="ok",
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        details={
                            "candidates_considered": candidates_considered,
                            "candidates_eligible": candidates_eligible,
                            "excluded_for_review": candidates_excluded_review,
                        },
                    )
                )

                # Step 7: Deterministic evidence-based ranking (zero LLM calls).
                t0 = time.perf_counter()
                ranked, sprint_notes = rank_eligible_candidates(
                    con,
                    normalized,
                    eligible_ids,
                    config=self._ranking_config,
                    max_candidates=request.max_candidates,
                )
                tools_called.append("ranking.rank_eligible_candidates")
                steps.append(
                    TraceStep(
                        step_name="rank_eligible_candidates",
                        tool_or_service="ranking.rank_eligible_candidates",
                        status="ok",
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                        details={"ranked_count": len(ranked)},
                    )
                )
            finally:
                con.close()

            # Step 8: Independently validate every evidence citation on disk/DB.
            t0 = time.perf_counter()
            verified_shortlist, verified_cnt, total_cnt, g_errors = validate_shortlist_groundedness(
                ranked,
                data_dir=self._data_dir,
                sprint_notes_by_candidate=sprint_notes,
            )
            tools_called.append("groundedness.validate_shortlist")
            errors.extend(g_errors)
            steps.append(
                TraceStep(
                    step_name="validate_groundedness",
                    tool_or_service="groundedness.validate_shortlist",
                    status="ok" if not g_errors else "failed",
                    latency_ms=round((time.perf_counter() - t0) * 1000.0, 3),
                    details={
                        "citations_verified": verified_cnt,
                        "citations_total": total_cnt,
                        "rejected_count": len(g_errors),
                    },
                )
            )

            # Step 9 & 10: Construct final response and persist run + trace.
            response = ShortlistResponse(
                status="completed",
                run_id=resolved_run_id,
                trace_id=resolved_run_id,
                requirement_id=normalized.requirement_id,
                normalized_requirement=normalized,
                candidates_considered=candidates_considered,
                candidates_eligible=candidates_eligible,
                candidates_requiring_review=candidates_excluded_review,
                shortlist=verified_shortlist,
                eligibility_decisions=decisions,
            )
            trace = ExecutionTrace(
                run_id=resolved_run_id,
                timestamp=timestamp,
                requirement_id=normalized.requirement_id,
                status="completed",
                steps=steps,
                tools_called=tools_called,
                candidates_considered=candidates_considered,
                candidates_eligible=candidates_eligible,
                candidates_excluded_review=candidates_excluded_review,
                candidates_shortlisted=len(verified_shortlist),
                provider_name="deterministic_offline",
                model_name=None,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                total_latency_ms=round((time.perf_counter() - overall_start) * 1000.0, 3),
                errors=errors,
            )
            save_shortlist_run_transactional(self._db_path, response, trace)
            return response, trace

        except RequirementNotFoundError as exc:
            msg = str(exc)
            errors.append(msg)
            steps.append(
                TraceStep(
                    step_name="load_requirement",
                    tool_or_service="duckdb.load_requirement",
                    status="failed",
                    latency_ms=round((time.perf_counter() - overall_start) * 1000.0, 3),
                    details={"error_code": "requirement_not_found"},
                )
            )
            response = ShortlistResponse(
                status="failed",
                run_id=resolved_run_id,
                trace_id=resolved_run_id,
                requirement_id=req_id_for_trace,
                error_code="requirement_not_found",
                error_message=msg,
            )
            trace = ExecutionTrace(
                run_id=resolved_run_id,
                timestamp=timestamp,
                requirement_id=req_id_for_trace,
                status="failed",
                steps=steps,
                tools_called=tools_called,
                provider_name="deterministic_offline",
                model_name=None,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                total_latency_ms=round((time.perf_counter() - overall_start) * 1000.0, 3),
                errors=errors,
            )
            save_shortlist_run_transactional(self._db_path, response, trace)
            return response, trace

        except Exception as exc:
            safe_error = f"{type(exc).__name__}: shortlist run failed safely."
            errors.append(safe_error)
            steps.append(
                TraceStep(
                    step_name="pipeline_error",
                    tool_or_service="shortlist_agent",
                    status="failed",
                    latency_ms=round((time.perf_counter() - overall_start) * 1000.0, 3),
                    details={"error_type": type(exc).__name__},
                )
            )
            response = ShortlistResponse(
                status="failed",
                run_id=resolved_run_id,
                trace_id=resolved_run_id,
                requirement_id=req_id_for_trace,
                normalized_requirement=normalized,
                error_code="internal_error",
                error_message=safe_error,
            )
            trace = ExecutionTrace(
                run_id=resolved_run_id,
                timestamp=timestamp,
                requirement_id=req_id_for_trace,
                status="failed",
                steps=steps,
                tools_called=tools_called,
                provider_name="deterministic_offline",
                model_name=None,
                prompt_tokens=0,
                completion_tokens=0,
                total_tokens=0,
                estimated_cost_usd=0.0,
                total_latency_ms=round((time.perf_counter() - overall_start) * 1000.0, 3),
                errors=errors,
            )
            save_shortlist_run_transactional(self._db_path, response, trace)
            return response, trace
