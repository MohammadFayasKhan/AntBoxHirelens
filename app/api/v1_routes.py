"""Versioned ``/api/v1`` FastAPI routes powering the AntBox Intelligence SaaS platform.

Security and privacy guarantees:
- All SQL queries are parameterized (zero string-interpolated user input).
- API keys are never returned by any endpoint and never accepted via ``PATCH /ai/settings``.
- Protected routes enforce ``dev_local`` vs ``production`` auth modes and per-role RBAC.
- Human review decisions are append-only in ``human_review_decisions``; original resume
  text and registration form rows are never silently rewritten.
- Inbox draft edits pass through ``validate_reply_safety`` and never send messages.
"""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import JSONResponse

from app.agents.inbox_agent import InboxAgent, MessageNotFoundError
from app.agents.shortlist_agent import ShortlistAgent
from app.config import Settings, get_project_root, resolve_data_dir
from app.database.platform_store import (
    append_audit_log,
    get_platform_table_counts,
    initialize_platform_schema,
    load_runtime_ai_settings,
    save_runtime_ai_settings,
)
from app.models.assistant import AssistantChatRequest, AssistantChatResponse
from app.models.inbox import InboxMessage, InboxResult, InboxTriageRequest
from app.models.platform import (
    AISettingsUpdateRequest,
    AuthUser,
    DashboardSummaryResponse,
    InboxDraftEditRequest,
    InboxDraftEditResponse,
    InboxMarkReviewedResponse,
    LoginRequest,
    LoginResponse,
    RequirementParseRequest,
    ReviewDecisionRecord,
    ReviewDecisionRequest,
)
from app.models.shortlist import ShortlistRequest, ShortlistResponse
from app.services.assistant import AssistantEngine, build_llm_answer, mock_assistant_factory
from app.services.auth import (
    authenticate_user,
    get_current_user,
    revoke_session_token,
)
from app.services.inbox_policy import validate_reply_safety
from app.services.llm.router import LLMRouter
from app.services.llm.telemetry import TelemetryRecorder
from app.services.requirements import parse_requirement_document
from app.services.voice import (
    GroqVoiceService,
    VoiceHealthResponse,
    VoiceSynthesisRequest,
    VoiceTranscriptionJsonRequest,
    VoiceTranscriptionResponse,
)


def _safe_json(val: Any, fallback: Any) -> Any:
    if val is None:
        return fallback
    if isinstance(val, (list, dict)):
        return val
    try:
        return json.loads(val)
    except (TypeError, json.JSONDecodeError):
        return fallback


def _table_set(con: duckdb.DuckDBPyConnection) -> set[str]:
    return {row[0] for row in con.execute("SHOW TABLES").fetchall()}


def _count_if_exists(con: duckdb.DuckDBPyConnection, tables: set[str], name: str) -> int:
    if name not in tables:
        return 0
    return int(con.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])


def _load_effective_ai_settings(db_path: Path, cfg: Settings) -> Settings:
    saved = load_runtime_ai_settings(db_path)
    if not saved:
        return cfg
    updates = {
        k: saved[k]
        for k in (
            "llm_provider_mode",
            "llm_primary_provider",
            "llm_secondary_provider",
            "llm_offline_fallback",
            "gemini_model",
            "groq_model",
            "llm_max_retries",
        )
        if k in saved
    }
    return cfg.model_copy(update=updates)


def _load_latest_eval_summary(project_root: Path) -> dict[str, Any] | None:
    eval_path = project_root / "evals" / "eval_results.json"
    if not eval_path.exists():
        return None
    try:
        data = json.loads(eval_path.read_text(encoding="utf-8"))
        data["evaluation_scope"] = "development_labels"
        return data
    except (OSError, json.JSONDecodeError):
        return None


def build_v1_router(cfg: Settings, telemetry: TelemetryRecorder) -> APIRouter:
    """Create the ``/api/v1`` router bound to ``cfg`` and the shared telemetry recorder."""
    router = APIRouter(prefix="/api/v1", tags=["v1"])
    project_root = get_project_root()

    def _db() -> Path:
        return cfg.resolved_db_path()

    def _auth(request: Request, roles: tuple[str, ...] | None = None) -> AuthUser:
        return get_current_user(
            request,
            db_path=_db(),
            settings=cfg,
            allowed_roles=roles,  # type: ignore[arg-type]
        )

    def _corr(request: Request) -> str | None:
        return getattr(request.state, "correlation_id", None)

    def _router_now() -> LLMRouter:
        eff = _load_effective_ai_settings(_db(), cfg)
        return LLMRouter.from_settings(eff, telemetry=telemetry)

    def _enriched_provider_status() -> dict[str, Any]:
        """Attach truthful runtime verification state from real telemetry rows.

        Having an API key in ``.env`` only proves a provider is *configured*, not that
        it answered a live request. We report ``live_verified`` only when telemetry
        records a real successful call for that provider.
        """
        status_obj = _router_now().get_provider_status()
        events = telemetry.recent_events(limit=200)
        for p in status_obj["providers"]:
            pname = p["provider"]
            p_events = [ev for ev in events if ev.provider_used == pname]
            ok_events = [ev for ev in p_events if ev.status in ("success", "fallback_success")]
            p["recent_calls"] = len(p_events)
            p["recent_tokens"] = sum(ev.total_tokens for ev in p_events)
            p["last_success_at"] = ok_events[0].timestamp.isoformat() if ok_events else None
            if pname == "mock":
                p["verification_status"] = "offline_fallback"
            elif not p["configured"]:
                p["verification_status"] = "unconfigured"
            elif ok_events:
                p["verification_status"] = "live_verified"
            else:
                p["verification_status"] = "configured_not_tested"
        return status_obj

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------
    @router.post("/auth/login", response_model=LoginResponse)
    def login(payload: LoginRequest, request: Request) -> LoginResponse:
        db_path = _db()
        if not db_path.exists():
            raise HTTPException(status_code=503, detail="Database is not initialized.")
        res = authenticate_user(db_path, payload.email, payload.password, cfg)
        if res is None:
            append_audit_log(
                db_path,
                actor_email=payload.email[:120],
                actor_role="anonymous",
                action="auth.login",
                resource_type="session",
                outcome="denied",
                correlation_id=_corr(request),
            )
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid email or password.",
            )
        token, expires_at, user = res
        append_audit_log(
            db_path,
            actor_email=user.email,
            actor_role=user.role,
            action="auth.login",
            resource_type="session",
            outcome="ok",
            correlation_id=_corr(request),
        )
        return LoginResponse(
            access_token=token,
            expires_at=expires_at,
            user=user,
            auth_mode=cfg.auth_mode,
        )

    @router.post("/auth/logout")
    def logout(request: Request) -> dict[str, bool]:
        auth_header = request.headers.get("Authorization", "")
        token = auth_header[7:].strip() if auth_header.startswith("Bearer ") else ""
        revoked = revoke_session_token(_db(), token, cfg) if token else False
        return {"revoked": revoked}

    @router.get("/auth/me", response_model=AuthUser)
    def me(request: Request) -> AuthUser:
        return _auth(request)

    # ------------------------------------------------------------------
    # Dashboard
    # ------------------------------------------------------------------
    @router.get("/dashboard/summary", response_model=DashboardSummaryResponse)
    def dashboard_summary(
        request: Request,
        requirement_id: str | None = Query(default=None, max_length=64),
    ) -> DashboardSummaryResponse:
        _auth(request)
        db_path = _db()
        if not db_path.exists():
            return DashboardSummaryResponse(
                synthetic_demo=cfg.synthetic_demo,
                total_candidates=0,
                processed_resumes=0,
                auto_ready_resumes=0,
                avg_profile_confidence=0.0,
                selected_requirement_id=None,
                selected_requirement_title=None,
                funnel_eligible_count=0,
                latest_shortlist_size=0,
                available_requirements=[],
                top_review_reasons=[],
                eligible_candidates_latest=0,
                human_review_queue_count=0,
                review_decisions_recorded=0,
                shortlisted_candidates_total=0,
                shortlist_runs_count=0,
                inbox_messages_count=0,
                pending_handoffs_count=0,
                safe_drafts_count=0,
                latest_evaluation=_load_latest_eval_summary(project_root),
                ai_provider_health=_enriched_provider_status(),
                top_shortlisted_matches=[],
                recent_handoffs=[],
                recent_activity=[],
            )

        con = duckdb.connect(str(db_path), read_only=True)
        try:
            tables = _table_set(con)
            total_candidates = _count_if_exists(con, tables, "candidates")
            processed_resumes = _count_if_exists(con, tables, "resume_profiles")
            review_count = _count_if_exists(con, tables, "human_review_queue")
            review_decisions = _count_if_exists(con, tables, "human_review_decisions")
            shortlist_runs = _count_if_exists(con, tables, "shortlist_runs")
            shortlisted_total = _count_if_exists(con, tables, "shortlist_candidates")
            inbox_total = _count_if_exists(con, tables, "inbox_messages")
            handoffs = _count_if_exists(con, tables, "inbox_human_handoffs")
            drafts = _count_if_exists(con, tables, "inbox_reply_drafts")

            auto_ready_resumes = max(0, processed_resumes - review_count)
            avg_profile_confidence = 0.0
            if "resume_profiles" in tables:
                conf_row = con.execute(
                    "SELECT AVG(overall_confidence) FROM resume_profiles"
                ).fetchone()
                if conf_row and conf_row[0] is not None:
                    avg_profile_confidence = round(float(conf_row[0]), 4)

            # Build list of requirements that actually have a completed run so the Overview
            # funnel always describes ONE clearly named requirement without mixing runs.
            available_requirements: list[dict[str, Any]] = []
            req_titles: dict[str, str] = {}
            if "normalized_requirements" in tables:
                for rr in con.execute(
                    "SELECT requirement_id, role_title FROM normalized_requirements ORDER BY requirement_id ASC"
                ).fetchall():
                    req_titles[str(rr[0])] = str(rr[1])

            if "shortlist_runs" in tables:
                for rr in con.execute(
                    """
                    SELECT DISTINCT requirement_id
                    FROM shortlist_runs
                    WHERE status = 'completed'
                    ORDER BY requirement_id ASC
                    """
                ).fetchall():
                    rid = str(rr[0])
                    available_requirements.append(
                        {"requirement_id": rid, "role_title": req_titles.get(rid, rid)}
                    )

            selected_req_id: str | None = None
            selected_req_title: str | None = None
            funnel_eligible_count = 0
            latest_shortlist_size = 0
            top_matches: list[dict[str, Any]] = []

            if "shortlist_runs" in tables:
                chosen_run = None
                if requirement_id and requirement_id.strip():
                    chosen_run = con.execute(
                        """
                        SELECT run_id, requirement_id, candidates_eligible, candidates_shortlisted
                        FROM shortlist_runs
                        WHERE status = 'completed' AND requirement_id = ?
                        ORDER BY executed_at DESC
                        LIMIT 1
                        """,
                        [requirement_id.strip().upper()],
                    ).fetchone()
                if chosen_run is None:
                    chosen_run = con.execute(
                        """
                        SELECT run_id, requirement_id, candidates_eligible, candidates_shortlisted
                        FROM shortlist_runs
                        WHERE status = 'completed'
                        ORDER BY executed_at DESC
                        LIMIT 1
                        """
                    ).fetchone()

                if chosen_run is not None:
                    lr_id = str(chosen_run[0])
                    selected_req_id = str(chosen_run[1])
                    selected_req_title = req_titles.get(selected_req_id, selected_req_id)
                    funnel_eligible_count = int(chosen_run[2] or 0)
                    latest_shortlist_size = int(chosen_run[3] or 0)

                    if "shortlist_candidates" in tables:
                        m_rows = con.execute(
                            """
                            SELECT rank, candidate_id, total_score, effective_cgpa,
                                   batch, city, reasons_json
                            FROM shortlist_candidates
                            WHERE run_id = ?
                            ORDER BY rank ASC
                            LIMIT 3
                            """,
                            [lr_id],
                        ).fetchall()
                        for mr in m_rows:
                            reasons = _safe_json(mr[6], [])
                            first_reason = (
                                str(reasons[0].get("summary", ""))
                                if reasons and isinstance(reasons[0], dict)
                                else ""
                            )
                            top_matches.append(
                                {
                                    "run_id": lr_id,
                                    "requirement_id": selected_req_id,
                                    "role_title": selected_req_title,
                                    "rank": int(mr[0]),
                                    "candidate_id": str(mr[1]),
                                    "total_score": round(float(mr[2]), 4),
                                    "effective_cgpa": round(float(mr[3]), 2),
                                    "batch": int(mr[4]),
                                    "city": str(mr[5]),
                                    "top_reason": first_reason,
                                }
                            )

            # Top 3 most common review reasons across profiles currently in the review queue.
            top_review_reasons: list[dict[str, Any]] = []
            if "human_review_queue" in tables:
                reason_counts: dict[str, int] = {}
                for (codes_raw,) in con.execute(
                    "SELECT flag_codes_json FROM human_review_queue"
                ).fetchall():
                    for code in _safe_json(codes_raw, []):
                        c_str = str(code)
                        reason_counts[c_str] = reason_counts.get(c_str, 0) + 1
                for code, cnt in sorted(reason_counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]:
                    top_review_reasons.append({"flag_code": code, "count": cnt})

            eligible_latest = funnel_eligible_count

            recent_handoffs: list[dict[str, Any]] = []
            if "inbox_human_handoffs" in tables:
                h_rows = con.execute(
                    """
                    SELECT message_id, category, handoff_reason, triggered_rules_json
                    FROM inbox_human_handoffs
                    ORDER BY
                        CASE category
                            WHEN 'complaint' THEN 0
                            WHEN 'personal_medical' THEN 1
                            WHEN 'about_another_student' THEN 2
                            WHEN 'offer_question' THEN 3
                            ELSE 4
                        END,
                        message_id ASC
                    LIMIT 4
                    """
                ).fetchall()
                for hr in h_rows:
                    recent_handoffs.append(
                        {
                            "message_id": str(hr[0]),
                            "category": str(hr[1]),
                            "handoff_reason": str(hr[2]),
                            "triggered_rules": _safe_json(hr[3], []),
                        }
                    )

            activity: list[dict[str, Any]] = []
            if "execution_traces" in tables:
                rows = con.execute(
                    """
                    SELECT run_id, requirement_id, status, timestamp, total_latency_ms
                    FROM execution_traces
                    ORDER BY timestamp DESC
                    LIMIT 6
                    """
                ).fetchall()
                for r in rows:
                    activity.append(
                        {
                            "type": "shortlist_run",
                            "id": str(r[0]),
                            "label": f"Shortlist {r[1]} ({r[2]})",
                            "timestamp": r[3].isoformat() if r[3] else None,
                            "latency_ms": float(r[4] or 0.0),
                        }
                    )
            if "audit_logs" in tables:
                rows = con.execute(
                    """
                    SELECT audit_id, action, actor_role, timestamp, outcome
                    FROM audit_logs
                    ORDER BY timestamp DESC
                    LIMIT 6
                    """
                ).fetchall()
                for r in rows:
                    activity.append(
                        {
                            "type": "audit",
                            "id": str(r[0]),
                            "label": f"{r[1]} by {r[2]} ({r[4]})",
                            "timestamp": r[3].isoformat() if r[3] else None,
                            "latency_ms": None,
                        }
                    )
            activity.sort(key=lambda item: item["timestamp"] or "", reverse=True)
        finally:
            con.close()

        return DashboardSummaryResponse(
            synthetic_demo=cfg.synthetic_demo,
            total_candidates=total_candidates,
            processed_resumes=processed_resumes,
            auto_ready_resumes=auto_ready_resumes,
            avg_profile_confidence=avg_profile_confidence,
            selected_requirement_id=selected_req_id,
            selected_requirement_title=selected_req_title,
            funnel_eligible_count=funnel_eligible_count,
            latest_shortlist_size=latest_shortlist_size,
            available_requirements=available_requirements,
            top_review_reasons=top_review_reasons,
            eligible_candidates_latest=eligible_latest,
            human_review_queue_count=review_count,
            review_decisions_recorded=review_decisions,
            shortlisted_candidates_total=shortlisted_total,
            shortlist_runs_count=shortlist_runs,
            inbox_messages_count=inbox_total,
            pending_handoffs_count=handoffs,
            safe_drafts_count=drafts,
            latest_evaluation=_load_latest_eval_summary(project_root),
            ai_provider_health=_enriched_provider_status(),
            top_shortlisted_matches=top_matches,
            recent_handoffs=recent_handoffs,
            recent_activity=activity[:10],
        )

    # ------------------------------------------------------------------
    # Candidates (Evidence-oriented view)
    # ------------------------------------------------------------------
    @router.get("/candidates")
    def list_candidates(
        request: Request,
        search: str = Query(default="", max_length=120),
        batch: int | None = Query(default=None),
        location: str = Query(default="", max_length=80),
        needs_review: bool | None = Query(default=None),
        sort_by: str = Query(default="candidate_id", max_length=40),
        sort_dir: str = Query(default="asc", max_length=8),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        _auth(request)
        # Whitelist sortable SQL expressions so raw query parameters never enter ORDER BY.
        sort_columns = {
            "candidate_id": "c.candidate_id",
            "effective_cgpa": "p.effective_cgpa",
            "overall_confidence": "p.overall_confidence",
            "skills_demonstrated_count": "p.skills_demonstrated_count",
            "batch": "c.batch",
        }
        order_col = sort_columns.get(sort_by, "c.candidate_id")
        order_dir = "DESC" if sort_dir.strip().lower() == "desc" else "ASC"
        order_sql = f"{order_col} {order_dir}, c.candidate_id ASC"

        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            if not {"candidates", "resume_profiles"}.issubset(tables):
                return {"items": [], "total": 0, "available_batches": [], "available_locations": []}

            available_batches = [
                int(r[0])
                for r in con.execute(
                    "SELECT DISTINCT batch FROM candidates ORDER BY batch ASC"
                ).fetchall()
            ]
            available_locations = [
                str(r[0])
                for r in con.execute(
                    "SELECT DISTINCT city FROM candidates ORDER BY city ASC"
                ).fetchall()
            ]

            clauses: list[str] = []
            params: list[Any] = []
            if search.strip():
                like = f"%{search.strip().lower()}%"
                clauses.append(
                    "(lower(c.candidate_id) LIKE ? OR lower(c.city) LIKE ? "
                    "OR lower(c.program) LIKE ? OR lower(c.university) LIKE ?)"
                )
                params.extend([like, like, like, like])
            if batch is not None:
                clauses.append("c.batch = ?")
                params.append(batch)
            if location.strip():
                clauses.append("lower(c.city) = lower(?)")
                params.append(location.strip())
            if needs_review is not None:
                clauses.append("p.needs_human_review = ?")
                params.append(needs_review)

            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            total = int(
                con.execute(
                    f"""
                    SELECT COUNT(*) FROM candidates c
                    JOIN resume_profiles p ON p.candidate_id = c.candidate_id
                    {where_sql}
                    """,
                    params,
                ).fetchone()[0]
            )
            rows = con.execute(
                f"""
                SELECT c.candidate_id, c.batch, c.city, c.program, c.university,
                       c.available_from, p.extraction_status, p.form_cgpa,
                       p.resume_cgpa, p.effective_cgpa, p.cgpa_mismatch,
                       p.skills_total_count, p.skills_demonstrated_count,
                       p.projects_count, p.internships_count,
                       p.overall_confidence, p.needs_human_review,
                       p.review_reasons_json
                FROM candidates c
                JOIN resume_profiles p ON p.candidate_id = c.candidate_id
                {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, limit, offset],
            ).fetchall()

            items = [
                {
                    "candidate_id": str(r[0]),
                    "batch": int(r[1]),
                    "city": str(r[2]),
                    "program": str(r[3]),
                    "university": str(r[4]),
                    "available_from": r[5].isoformat() if r[5] else None,
                    "extraction_status": str(r[6]),
                    "form_cgpa": float(r[7]),
                    "resume_cgpa": float(r[8]) if r[8] is not None else None,
                    "effective_cgpa": float(r[9]),
                    "cgpa_mismatch": bool(r[10]),
                    "skills_total_count": int(r[11]),
                    "skills_demonstrated_count": int(r[12]),
                    "projects_count": int(r[13]),
                    "internships_count": int(r[14]),
                    "overall_confidence": float(r[15]),
                    "needs_human_review": bool(r[16]),
                    "review_reasons": _safe_json(r[17], []),
                }
                for r in rows
            ]
            return {
                "items": items,
                "total": total,
                "available_batches": available_batches,
                "available_locations": available_locations,
                "synthetic_demo": cfg.synthetic_demo,
            }
        finally:
            con.close()

    @router.get("/candidates/{candidate_id}")
    def get_candidate_detail(candidate_id: str, request: Request) -> dict[str, Any]:
        _auth(request)
        cid = candidate_id.strip().upper()
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            c_row = con.execute(
                """
                SELECT candidate_id, university, program, batch, cgpa, city,
                       available_from, role_preferences_json
                FROM candidates WHERE candidate_id = ?
                """,
                [cid],
            ).fetchone()
            if c_row is None:
                raise HTTPException(status_code=404, detail=f"Candidate '{cid}' not found.")

            p_row = con.execute(
                """
                SELECT profile_json, source_file, source_sha256, extraction_status,
                       overall_confidence, needs_human_review, review_reasons_json
                FROM resume_profiles WHERE candidate_id = ?
                """,
                [cid],
            ).fetchone()
            profile = _safe_json(p_row[0], {}) if p_row else {}

            flags: list[dict[str, Any]] = []
            if "profile_quality_flags" in tables:
                f_rows = con.execute(
                    """
                    SELECT flag_code, severity, requires_review, reason, line_id, start_char, end_char
                    FROM profile_quality_flags WHERE candidate_id = ? ORDER BY flag_index
                    """,
                    [cid],
                ).fetchall()
                flags = [
                    {
                        "flag_code": str(r[0]),
                        "severity": str(r[1]),
                        "requires_review": bool(r[2]),
                        "reason": str(r[3]),
                        "line_id": r[4],
                        "start_char": r[5],
                        "end_char": r[6],
                    }
                    for r in f_rows
                ]

            sprint_info: dict[str, Any] | None = None
            if "sprints" in tables:
                s_row = con.execute(
                    "SELECT sprint, score, reviewer_note FROM sprints WHERE candidate_id = ?",
                    [cid],
                ).fetchone()
                if s_row:
                    sprint_info = {
                        "track": str(s_row[0]),
                        "score": int(s_row[1]),
                        "reviewer_note": str(s_row[2]),
                    }

            decisions: list[dict[str, Any]] = []
            if "human_review_decisions" in tables:
                d_rows = con.execute(
                    """
                    SELECT decision_id, reviewer_id, reviewer_email, reviewer_role,
                           decision, explanation, confirmed_cgpa, created_at
                    FROM human_review_decisions
                    WHERE candidate_id = ?
                    ORDER BY created_at DESC
                    """,
                    [cid],
                ).fetchall()
                decisions = [
                    {
                        "decision_id": str(r[0]),
                        "reviewer_id": str(r[1]),
                        "reviewer_email": str(r[2]),
                        "reviewer_role": str(r[3]),
                        "decision": str(r[4]),
                        "explanation": str(r[5]),
                        "confirmed_cgpa": float(r[6]) if r[6] is not None else None,
                        "created_at": r[7].isoformat() if r[7] else None,
                    }
                    for r in d_rows
                ]

            skills = profile.get("skills", [])
            demonstrated = [s for s in skills if s.get("is_demonstrated")]
            listed_only = [s for s in skills if not s.get("is_demonstrated")]

            return {
                "synthetic_demo": cfg.synthetic_demo,
                "registration_data": {
                    "candidate_id": str(c_row[0]),
                    "university": str(c_row[1]),
                    "program": str(c_row[2]),
                    "batch": int(c_row[3]),
                    "form_cgpa": float(c_row[4]),
                    "city": str(c_row[5]),
                    "available_from": c_row[6].isoformat() if c_row[6] else None,
                    "role_preferences": _safe_json(c_row[7], []),
                },
                "resume_extracted": {
                    "source_file": str(p_row[1]) if p_row else None,
                    "source_sha256": str(p_row[2]) if p_row else None,
                    "extraction_status": str(p_row[3]) if p_row else "missing",
                    "overall_confidence": float(p_row[4]) if p_row else 0.0,
                    "confidence_is_heuristic": True,
                    "needs_human_review": bool(p_row[5]) if p_row else True,
                    "review_reasons": _safe_json(p_row[6], []) if p_row else [],
                    "cgpa": profile.get("cgpa"),
                    "demonstrated_skills": demonstrated,
                    "listed_only_skills": listed_only,
                    "projects": profile.get("projects", []),
                    "internships": profile.get("internships", []),
                    "links_count": len(profile.get("links", [])),
                    "field_confidences": profile.get("field_confidences", []),
                    "quality_flags": flags,
                },
                "sprint": sprint_info,
                "manual_review_decisions": decisions,
            }
        finally:
            con.close()

    # ------------------------------------------------------------------
    # Requirements & Shortlist Studio
    # ------------------------------------------------------------------
    @router.get("/requirements")
    def list_requirements(request: Request) -> dict[str, Any]:
        _auth(request)
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            if "normalized_requirements" not in tables:
                return {"items": []}
            rows = con.execute(
                """
                SELECT requirement_id, doc_type, partner_name, role_title,
                       must_have_skills_json, nice_to_have_skills_json,
                       eligible_batches_json, min_cgpa, work_arrangement,
                       work_location, start_date, needs_clarification,
                       clarifying_question, unresolved_rule, contradictions_json,
                       missing_critical_fields_json
                FROM normalized_requirements
                ORDER BY requirement_id ASC
                """
            ).fetchall()
            items = [
                {
                    "requirement_id": str(r[0]),
                    "doc_type": str(r[1]),
                    "partner_name": r[2],
                    "role_title": str(r[3]),
                    "must_have_skills": _safe_json(r[4], []),
                    "nice_to_have_skills": _safe_json(r[5], []),
                    "eligible_batches": _safe_json(r[6], []),
                    "min_cgpa": float(r[7]) if r[7] is not None else None,
                    "work_arrangement": str(r[8]),
                    "work_location": r[9],
                    "start_date": r[10].isoformat() if r[10] else None,
                    "needs_clarification": bool(r[11]),
                    "clarifying_question": r[12],
                    "unresolved_rule": r[13],
                    "contradictions": _safe_json(r[14], []),
                    "missing_critical_fields": _safe_json(r[15], []),
                }
                for r in rows
            ]
            return {"items": items}
        finally:
            con.close()

    @router.post("/requirements/parse")
    def parse_requirement(payload: RequirementParseRequest, request: Request) -> dict[str, Any]:
        _auth(request, ("admin", "recruiter"))
        req_id = payload.requirement_id or f"PREVIEW-{uuid.uuid4().hex[:6].upper()}"
        parsed = parse_requirement_document(
            requirement_id=req_id,
            raw_text=payload.requirement_text,
            doc_type="inline",
            source_doc_id=req_id,
        )
        return parsed.model_dump(mode="json")

    @router.get("/shortlists")
    def list_shortlists(request: Request) -> dict[str, Any]:
        _auth(request)
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            if "shortlist_runs" not in tables:
                return {"items": []}
            rows = con.execute(
                """
                SELECT run_id, requirement_id, status, executed_at,
                       candidates_considered, candidates_eligible,
                       candidates_requiring_review, candidates_shortlisted,
                       clarifying_question, unresolved_rule
                FROM shortlist_runs
                ORDER BY executed_at DESC
                LIMIT 50
                """
            ).fetchall()
            items = [
                {
                    "run_id": str(r[0]),
                    "requirement_id": str(r[1]),
                    "status": str(r[2]),
                    "executed_at": r[3].isoformat() if r[3] else None,
                    "candidates_considered": int(r[4]),
                    "candidates_eligible": int(r[5]),
                    "candidates_requiring_review": int(r[6]),
                    "candidates_shortlisted": int(r[7]),
                    "clarifying_question": r[8],
                    "unresolved_rule": r[9],
                }
                for r in rows
            ]
            return {"items": items}
        finally:
            con.close()

    @router.get("/shortlists/{run_id}")
    def get_shortlist_run(run_id: str, request: Request) -> dict[str, Any]:
        _auth(request)
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            run_row = con.execute(
                """
                SELECT run_id, requirement_id, status, executed_at,
                       candidates_considered, candidates_eligible,
                       candidates_requiring_review, candidates_shortlisted,
                       clarifying_question, unresolved_rule, error_code, error_message
                FROM shortlist_runs WHERE run_id = ?
                """,
                [run_id],
            ).fetchone()
            if run_row is None:
                raise HTTPException(status_code=404, detail=f"Shortlist run '{run_id}' not found.")

            cand_rows = con.execute(
                """
                SELECT rank, candidate_id, effective_cgpa, batch, city,
                       available_from, total_score, score_breakdown_json, reasons_json,
                       prompt_injection_flagged
                FROM shortlist_candidates WHERE run_id = ? ORDER BY rank ASC
                """,
                [run_id],
            ).fetchall()
            exclusions = con.execute(
                """
                SELECT candidate_id, excluded_for_review, batch_passed, cgpa_passed,
                       location_passed, availability_passed, effective_cgpa, rejection_reasons_json
                FROM eligibility_decisions
                WHERE run_id = ? AND is_eligible = FALSE
                ORDER BY candidate_id ASC
                LIMIT 100
                """,
                [run_id],
            ).fetchall()
            trace_row = con.execute(
                """
                SELECT steps_json, tools_called_json, provider_name, model_name,
                       prompt_tokens, completion_tokens, total_tokens,
                       estimated_cost_usd, total_latency_ms, errors_json
                FROM execution_traces WHERE run_id = ?
                """,
                [run_id],
            ).fetchone()

            return {
                "run_id": str(run_row[0]),
                "requirement_id": str(run_row[1]),
                "status": str(run_row[2]),
                "executed_at": run_row[3].isoformat() if run_row[3] else None,
                "candidates_considered": int(run_row[4]),
                "candidates_eligible": int(run_row[5]),
                "candidates_requiring_review": int(run_row[6]),
                "candidates_shortlisted": int(run_row[7]),
                "clarifying_question": run_row[8],
                "unresolved_rule": run_row[9],
                "error_code": run_row[10],
                "error_message": run_row[11],
                "shortlist": [
                    {
                        "rank": int(r[0]),
                        "candidate_id": str(r[1]),
                        "effective_cgpa": float(r[2]),
                        "batch": int(r[3]),
                        "city": str(r[4]),
                        "available_from": r[5].isoformat() if r[5] else None,
                        "total_score": float(r[6]),
                        "score_breakdown": _safe_json(r[7], {}),
                        "reasons": _safe_json(r[8], []),
                        "prompt_injection_flagged": bool(r[9]),
                    }
                    for r in cand_rows
                ],
                "excluded_sample": [
                    {
                        "candidate_id": str(r[0]),
                        "excluded_for_review": bool(r[1]),
                        "batch_passed": bool(r[2]),
                        "cgpa_passed": bool(r[3]),
                        "location_passed": bool(r[4]),
                        "availability_passed": bool(r[5]),
                        "effective_cgpa": float(r[6]),
                        "rejection_reasons": _safe_json(r[7], []),
                    }
                    for r in exclusions
                ],
                "trace": (
                    {
                        "steps": _safe_json(trace_row[0], []),
                        "tools_called": _safe_json(trace_row[1], []),
                        "provider_name": str(trace_row[2]),
                        "model_name": trace_row[3],
                        "prompt_tokens": int(trace_row[4]),
                        "completion_tokens": int(trace_row[5]),
                        "total_tokens": int(trace_row[6]),
                        "estimated_cost_usd": float(trace_row[7]),
                        "total_latency_ms": float(trace_row[8]),
                        "errors": _safe_json(trace_row[9], []),
                    }
                    if trace_row
                    else None
                ),
            }
        finally:
            con.close()

    @router.post("/shortlists/run", response_model=ShortlistResponse)
    def run_shortlist(
        payload: ShortlistRequest, request: Request
    ) -> ShortlistResponse | JSONResponse:
        user = _auth(request, ("admin", "recruiter"))
        data_dir = resolve_data_dir(cfg) if cfg.data_dir or not cfg.synthetic_demo else _db().parent
        agent = ShortlistAgent(db_path=_db(), data_dir=data_dir)
        response, _ = agent.run(payload)
        append_audit_log(
            _db(),
            actor_email=user.email,
            actor_role=user.role,
            action="shortlist.run",
            resource_type="requirement",
            resource_id=response.requirement_id,
            outcome=response.status,
            correlation_id=_corr(request),
            details={"run_id": response.run_id, "shortlisted": len(response.shortlist)},
        )
        if response.status == "failed":
            http_code = 404 if response.error_code == "requirement_not_found" else 500
            return JSONResponse(status_code=http_code, content=response.model_dump(mode="json"))
        return response

    # ------------------------------------------------------------------
    # Human Review Queue (Immutable Append-Only Decisions)
    # ------------------------------------------------------------------
    @router.get("/review-queue")
    def list_review_queue(
        request: Request,
        reason_filter: str = Query(default="", max_length=80),
        severity: str = Query(default="", max_length=32),
    ) -> dict[str, Any]:
        _auth(request)
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            if "human_review_queue" not in tables:
                return {"items": [], "available_reasons": []}
            rows = con.execute(
                """
                SELECT q.candidate_id, q.extraction_status, q.overall_confidence,
                       q.highest_severity, q.reasons_json, q.flag_codes_json,
                       p.form_cgpa, p.resume_cgpa, p.effective_cgpa
                FROM human_review_queue q
                LEFT JOIN resume_profiles p ON p.candidate_id = q.candidate_id
                ORDER BY
                    CASE q.highest_severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'warning' THEN 2 ELSE 3 END,
                    q.overall_confidence ASC,
                    q.candidate_id ASC
                """
            ).fetchall()

            latest_decisions: dict[str, dict[str, Any]] = {}
            if "human_review_decisions" in tables:
                d_rows = con.execute(
                    """
                    SELECT candidate_id, decision, explanation, reviewer_email, created_at
                    FROM human_review_decisions
                    ORDER BY created_at ASC
                    """
                ).fetchall()
                for dr in d_rows:
                    latest_decisions[str(dr[0])] = {
                        "decision": str(dr[1]),
                        "explanation": str(dr[2]),
                        "reviewer_email": str(dr[3]),
                        "created_at": dr[4].isoformat() if dr[4] else None,
                    }

            all_codes: set[str] = set()
            items: list[dict[str, Any]] = []
            for r in rows:
                codes = _safe_json(r[5], [])
                all_codes.update(str(c) for c in codes)
                if reason_filter and reason_filter not in codes:
                    continue
                if severity and str(r[3]) != severity:
                    continue
                cid = str(r[0])
                items.append(
                    {
                        "candidate_id": cid,
                        "extraction_status": str(r[1]),
                        "overall_confidence": float(r[2]),
                        "highest_severity": str(r[3]),
                        "reasons": _safe_json(r[4], []),
                        "flag_codes": codes,
                        "form_cgpa": float(r[6]) if r[6] is not None else None,
                        "resume_cgpa": float(r[7]) if r[7] is not None else None,
                        "effective_cgpa": float(r[8]) if r[8] is not None else None,
                        "latest_decision": latest_decisions.get(cid),
                    }
                )
            return {"items": items, "available_reasons": sorted(all_codes)}
        finally:
            con.close()

    @router.post("/review-queue/{candidate_id}/decisions", response_model=ReviewDecisionRecord)
    def record_review_decision(
        candidate_id: str,
        payload: ReviewDecisionRequest,
        request: Request,
    ) -> ReviewDecisionRecord:
        user = _auth(request, ("admin", "reviewer"))
        cid = candidate_id.strip().upper()
        db_path = _db()
        decision_id = f"DEC-{uuid.uuid4().hex[:12].upper()}"
        now = datetime.now(UTC)

        con = duckdb.connect(str(db_path))
        try:
            initialize_platform_schema(con)
            exists = con.execute(
                "SELECT 1 FROM candidates WHERE candidate_id = ?", [cid]
            ).fetchone()
            if exists is None:
                raise HTTPException(status_code=404, detail=f"Candidate '{cid}' not found.")

            # Append-only insert: NEVER mutates original resume or registration CGPA.
            con.execute(
                """
                INSERT INTO human_review_decisions (
                    decision_id, candidate_id, reviewer_id, reviewer_email,
                    reviewer_role, decision, explanation, confirmed_cgpa, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    decision_id,
                    cid,
                    user.user_id,
                    user.email,
                    user.role,
                    payload.decision,
                    payload.explanation.strip(),
                    payload.confirmed_cgpa,
                    now,
                ],
            )
        finally:
            con.close()

        append_audit_log(
            db_path,
            actor_email=user.email,
            actor_role=user.role,
            action="review.decision_recorded",
            resource_type="candidate",
            resource_id=cid,
            outcome="ok",
            correlation_id=_corr(request),
            details={"decision_id": decision_id, "decision": payload.decision},
        )
        return ReviewDecisionRecord(
            decision_id=decision_id,
            candidate_id=cid,
            reviewer_id=user.user_id,
            reviewer_email=user.email,
            reviewer_role=user.role,
            decision=payload.decision,
            explanation=payload.explanation.strip(),
            confirmed_cgpa=payload.confirmed_cgpa,
            created_at=now,
        )

    # ------------------------------------------------------------------
    # Inbox Operations (Safe drafts only; never auto-sends)
    # ------------------------------------------------------------------
    @router.get("/inbox/messages")
    def list_inbox_messages(
        request: Request,
        category: str = Query(default="", max_length=64),
        channel: str = Query(default="", max_length=32),
        handoff_only: bool | None = Query(default=None),
        limit: int = Query(default=120, ge=1, le=200),
    ) -> dict[str, Any]:
        _auth(request)
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            if "inbox_classifications" not in tables:
                return {"items": [], "categories": []}

            clauses: list[str] = []
            params: list[Any] = []
            if category:
                clauses.append("c.category = ?")
                params.append(category)
            if channel:
                clauses.append("c.channel = ?")
                params.append(channel)
            if handoff_only is not None:
                clauses.append("c.handoff_required = ?")
                params.append(handoff_only)
            where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

            rows = con.execute(
                f"""
                SELECT c.message_id, c.channel, c.from_type, c.category,
                       c.confidence, c.handoff_required, c.handoff_reason,
                       c.is_mixed_request, c.injection_detected, c.trace_id,
                       d.draft_text, d.safety_checks_passed, h.triggered_rules_json,
                       h.overrode_llm
                FROM inbox_classifications c
                LEFT JOIN inbox_reply_drafts d ON d.message_id = c.message_id
                LEFT JOIN inbox_human_handoffs h ON h.message_id = c.message_id
                {where_sql}
                ORDER BY c.handoff_required DESC, c.message_id ASC
                LIMIT ?
                """,
                [*params, limit],
            ).fetchall()

            edited_drafts: dict[str, dict[str, Any]] = {}
            if "inbox_draft_edits" in tables:
                e_rows = con.execute(
                    """
                    SELECT message_id, draft_text, safety_checks_passed, edited_by, edited_at
                    FROM inbox_draft_edits ORDER BY edited_at ASC
                    """
                ).fetchall()
                for er in e_rows:
                    edited_drafts[str(er[0])] = {
                        "draft_text": str(er[1]),
                        "safety_checks_passed": bool(er[2]),
                        "edited_by": str(er[3]),
                        "edited_at": er[4].isoformat() if er[4] else None,
                    }

            reviewed_map: dict[str, dict[str, Any]] = {}
            if "inbox_review_status" in tables:
                rv_rows = con.execute(
                    """
                    SELECT message_id, reviewed, reviewed_by, reviewed_at
                    FROM inbox_review_status
                    """
                ).fetchall()
                for rv in rv_rows:
                    reviewed_map[str(rv[0])] = {
                        "reviewed": bool(rv[1]),
                        "reviewed_by": str(rv[2]),
                        "reviewed_at": rv[3].isoformat() if rv[3] else None,
                    }

            cats = [
                str(r[0])
                for r in con.execute(
                    "SELECT DISTINCT category FROM inbox_classifications ORDER BY category ASC"
                ).fetchall()
            ]
            items = []
            for r in rows:
                mid = str(r[0])
                edit_info = edited_drafts.get(mid)
                rev_info = reviewed_map.get(mid)
                items.append(
                    {
                        "message_id": mid,
                        "channel": str(r[1]),
                        "from_type": str(r[2]),
                        "category": str(r[3]),
                        "confidence": float(r[4]),
                        "handoff_required": bool(r[5]),
                        "handoff_reason": r[6],
                        "is_mixed_request": bool(r[7]),
                        "injection_detected": bool(r[8]),
                        "trace_id": str(r[9]),
                        "reply_draft": edit_info["draft_text"] if edit_info else r[10],
                        "draft_safety_passed": (
                            edit_info["safety_checks_passed"]
                            if edit_info
                            else (bool(r[11]) if r[11] is not None else None)
                        ),
                        "draft_edited_by": edit_info["edited_by"] if edit_info else None,
                        "draft_reviewed": bool(rev_info["reviewed"]) if rev_info else False,
                        "draft_reviewed_by": rev_info["reviewed_by"] if rev_info else None,
                        "draft_reviewed_at": rev_info["reviewed_at"] if rev_info else None,
                        "triggered_rules": _safe_json(r[12], []),
                        "overrode_llm": bool(r[13]) if r[13] is not None else False,
                        "auto_sent": False,
                    }
                )
            return {"items": items, "categories": cats}
        finally:
            con.close()

    @router.put("/inbox/messages/{message_id}/draft", response_model=InboxDraftEditResponse)
    def save_inbox_draft_edit(
        message_id: str,
        payload: InboxDraftEditRequest,
        request: Request,
    ) -> InboxDraftEditResponse:
        user = _auth(request, ("admin", "recruiter"))
        mid = message_id.strip()
        db_path = _db()
        con = duckdb.connect(str(db_path), read_only=True)
        try:
            row = con.execute(
                "SELECT handoff_required, category FROM inbox_classifications WHERE message_id = ?",
                [mid],
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Inbox message '{mid}' not found.")
            if bool(row[0]):
                raise HTTPException(
                    status_code=400,
                    detail=f"Cannot save an automated draft for mandatory handoff message ('{row[1]}').",
                )
        finally:
            con.close()

        ok, blocked = validate_reply_safety(payload.draft_text)
        now = datetime.now(UTC)
        con = duckdb.connect(str(db_path))
        try:
            initialize_platform_schema(con)
            con.execute(
                """
                INSERT INTO inbox_draft_edits (
                    edit_id, message_id, draft_text, safety_checks_passed,
                    blocked_reasons_json, edited_by, edited_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    f"DRF-{uuid.uuid4().hex[:12].upper()}",
                    mid,
                    payload.draft_text.strip(),
                    ok,
                    json.dumps(blocked),
                    user.email,
                    now,
                ],
            )
        finally:
            con.close()

        append_audit_log(
            db_path,
            actor_email=user.email,
            actor_role=user.role,
            action="inbox.draft_edited",
            resource_type="inbox_message",
            resource_id=mid,
            outcome="ok" if ok else "blocked_unsafe",
            correlation_id=_corr(request),
            details={"safety_checks_passed": ok, "blocked_reasons": blocked},
        )
        return InboxDraftEditResponse(
            message_id=mid,
            draft_text=payload.draft_text.strip(),
            safety_checks_passed=ok,
            blocked_reasons=blocked,
            edited_by=user.email,
            edited_at=now,
            auto_sent=False,
        )

    @router.post(
        "/inbox/messages/{message_id}/reviewed",
        response_model=InboxMarkReviewedResponse,
    )
    def mark_inbox_draft_reviewed(
        message_id: str,
        request: Request,
    ) -> InboxMarkReviewedResponse:
        """Persist that a recruiter reviewed a routine draft without sending anything."""
        user = _auth(request, ("admin", "recruiter"))
        mid = message_id.strip()
        db_path = _db()
        con = duckdb.connect(str(db_path), read_only=True)
        try:
            row = con.execute(
                "SELECT handoff_required, category FROM inbox_classifications WHERE message_id = ?",
                [mid],
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail=f"Inbox message '{mid}' not found.")
            if bool(row[0]):
                raise HTTPException(
                    status_code=400,
                    detail="Mandatory handoff messages cannot be marked as reviewed draft replies.",
                )
        finally:
            con.close()

        now = datetime.now(UTC)
        con = duckdb.connect(str(db_path))
        try:
            initialize_platform_schema(con)
            con.execute(
                """
                INSERT OR REPLACE INTO inbox_review_status (
                    message_id, reviewed, reviewed_by, reviewed_at
                ) VALUES (?, TRUE, ?, ?)
                """,
                [mid, user.email, now],
            )
        finally:
            con.close()

        append_audit_log(
            db_path,
            actor_email=user.email,
            actor_role=user.role,
            action="inbox.draft_marked_reviewed",
            resource_type="inbox_message",
            resource_id=mid,
            outcome="ok",
            correlation_id=_corr(request),
            details={"auto_sent": False},
        )
        return InboxMarkReviewedResponse(
            message_id=mid,
            reviewed=True,
            reviewed_by=user.email,
            reviewed_at=now,
            auto_sent=False,
        )

    @router.post("/inbox/classify", response_model=InboxResult)
    def classify_inbox_v1(
        payload: InboxTriageRequest, request: Request
    ) -> InboxResult | JSONResponse:
        _auth(request, ("admin", "recruiter"))
        agent = InboxAgent(db_path=_db(), prompts_dir=cfg.resolved_prompts_dir(), settings=cfg)
        try:
            if payload.message_id is not None:
                res, _ = agent.triage_by_id(payload.message_id)
            else:
                assert payload.message is not None
                res, _ = agent.triage_message(payload.message)
            return res
        except MessageNotFoundError as exc:
            return JSONResponse(
                status_code=404,
                content={"error_code": "message_not_found", "error_message": str(exc)},
            )

    # ------------------------------------------------------------------
    # Evaluations
    # ------------------------------------------------------------------
    @router.get("/evaluations/latest")
    def get_latest_evaluation(request: Request) -> dict[str, Any]:
        _auth(request)
        summary = _load_latest_eval_summary(project_root)
        if summary is None:
            raise HTTPException(
                status_code=404,
                detail="No evaluation report found yet. Run `make eval DATA=labels/dev`.",
            )
        return summary

    @router.post("/evaluations/run")
    def run_live_evaluation(request: Request) -> dict[str, Any]:
        user = _auth(request, ("admin", "recruiter"))
        if cfg.synthetic_demo:
            raise HTTPException(
                status_code=400,
                detail="Live dev-label evaluation is unavailable in synthetic demo mode.",
            )
        try:
            data_dir = resolve_data_dir(cfg)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        labels_dir = data_dir / "labels" / "dev"
        if not labels_dir.exists():
            raise HTTPException(
                status_code=400,
                detail="labels/dev directory is not available in this environment.",
            )

        from evals.runner import run_evaluation

        report = run_evaluation(
            labels_dir=labels_dir,
            data_dir=data_dir,
            db_path=_db(),
            prompts_dir=cfg.resolved_prompts_dir(),
            extra_cases_path=project_root / "evals" / "extra_cases.json",
            output_dir=project_root / "evals",
            seed=cfg.seed,
        )
        append_audit_log(
            _db(),
            actor_email=user.email,
            actor_role=user.role,
            action="evaluation.run",
            resource_type="labels_dev",
            resource_id="dev",
            outcome="pass" if report.release_gate.passed else "fail",
            correlation_id=_corr(request),
            details={"exit_code": report.release_gate.exit_code},
        )
        payload = report.model_dump(mode="json")
        payload["evaluation_scope"] = "development_labels"
        return payload

    # ------------------------------------------------------------------
    # AI Control Center (Zero API keys exposed or accepted)
    # ------------------------------------------------------------------
    @router.get("/ai/providers/health")
    def ai_providers_health(request: Request) -> dict[str, Any]:
        _auth(request)
        return _enriched_provider_status()

    @router.get("/ai/telemetry")
    def ai_telemetry(
        request: Request, limit: int = Query(default=100, ge=1, le=500)
    ) -> dict[str, Any]:
        _auth(request)
        return telemetry.summary(limit=limit)

    @router.patch("/ai/settings")
    def update_ai_settings(payload: AISettingsUpdateRequest, request: Request) -> dict[str, Any]:
        user = _auth(request, ("admin",))
        data = payload.model_dump(mode="json")
        save_runtime_ai_settings(_db(), data, updated_by=user.email)
        append_audit_log(
            _db(),
            actor_email=user.email,
            actor_role=user.role,
            action="ai.settings_updated",
            resource_type="runtime_settings",
            resource_id="ai_provider_config",
            outcome="ok",
            correlation_id=_corr(request),
            details=data,
        )
        return {
            "saved": True,
            "updated_by": user.email,
            "settings": data,
            "health": _enriched_provider_status(),
        }

    # ------------------------------------------------------------------
    # Traces & System Settings
    # ------------------------------------------------------------------
    @router.get("/traces")
    def list_traces(
        request: Request, limit: int = Query(default=50, ge=1, le=200)
    ) -> dict[str, Any]:
        _auth(request)
        con = duckdb.connect(str(_db()), read_only=True)
        try:
            tables = _table_set(con)
            shortlist_traces: list[dict[str, Any]] = []
            inbox_traces: list[dict[str, Any]] = []
            if "execution_traces" in tables:
                rows = con.execute(
                    """
                    SELECT run_id, requirement_id, status, timestamp, provider_name,
                           total_tokens, estimated_cost_usd, total_latency_ms
                    FROM execution_traces ORDER BY timestamp DESC LIMIT ?
                    """,
                    [limit],
                ).fetchall()
                shortlist_traces = [
                    {
                        "trace_id": str(r[0]),
                        "requirement_id": str(r[1]),
                        "status": str(r[2]),
                        "timestamp": r[3].isoformat() if r[3] else None,
                        "provider_name": str(r[4]),
                        "total_tokens": int(r[5]),
                        "estimated_cost_usd": float(r[6]),
                        "latency_ms": float(r[7]),
                    }
                    for r in rows
                ]
            if "inbox_execution_traces" in tables:
                rows = con.execute(
                    """
                    SELECT trace_id, message_id, status, timestamp, provider_name,
                           llm_skipped_for_privacy, total_tokens, estimated_cost_usd, latency_ms
                    FROM inbox_execution_traces ORDER BY timestamp DESC LIMIT ?
                    """,
                    [limit],
                ).fetchall()
                inbox_traces = [
                    {
                        "trace_id": str(r[0]),
                        "message_id": str(r[1]),
                        "status": str(r[2]),
                        "timestamp": r[3].isoformat() if r[3] else None,
                        "provider_name": str(r[4]),
                        "llm_skipped_for_privacy": bool(r[5]),
                        "total_tokens": int(r[6]),
                        "estimated_cost_usd": float(r[7]),
                        "latency_ms": float(r[8]),
                    }
                    for r in rows
                ]
            return {"shortlist_traces": shortlist_traces, "inbox_traces": inbox_traces}
        finally:
            con.close()

    @router.get("/system/status")
    def system_status(request: Request) -> dict[str, Any]:
        _auth(request, ("admin",))
        db_path = _db()
        db_exists = db_path.exists()
        tables_count = 0
        platform_counts: dict[str, int] = {}
        audit_rows: list[dict[str, Any]] = []
        users_list: list[dict[str, Any]] = []

        if db_exists:
            # Keep GET /system/status strictly read-only so concurrent read-only GET requests
            # (dashboard summary, AI telemetry, provider health) never hit a DuckDB RW/RO lock
            # mismatch. Development accounts are already seeded during FastAPI lifespan startup.
            con = duckdb.connect(str(db_path), read_only=True)
            try:
                tables = _table_set(con)
                tables_count = len(tables)
                platform_counts = get_platform_table_counts(con)
                if "audit_logs" in tables:
                    rows = con.execute(
                        """
                        SELECT audit_id, timestamp, correlation_id, actor_email,
                               actor_role, action, resource_type, resource_id, outcome
                        FROM audit_logs ORDER BY timestamp DESC LIMIT 50
                        """
                    ).fetchall()
                    audit_rows = [
                        {
                            "audit_id": str(r[0]),
                            "timestamp": r[1].isoformat() if r[1] else None,
                            "correlation_id": r[2],
                            "actor_email": str(r[3]),
                            "actor_role": str(r[4]),
                            "action": str(r[5]),
                            "resource_type": str(r[6]),
                            "resource_id": r[7],
                            "outcome": str(r[8]),
                        }
                        for r in rows
                    ]
                if "users" in tables:
                    u_rows = con.execute(
                        "SELECT user_id, email, display_name, role, is_active FROM users ORDER BY user_id"
                    ).fetchall()
                    users_list = [
                        {
                            "user_id": str(r[0]),
                            "email": str(r[1]),
                            "display_name": str(r[2]),
                            "role": str(r[3]),
                            "is_active": bool(r[4]),
                        }
                        for r in u_rows
                    ]
            finally:
                con.close()

        return {
            "database_ready": db_exists,
            "database_tables_count": tables_count,
            "platform_table_counts": platform_counts,
            "configuration": {
                "auth_mode": cfg.auth_mode,
                "synthetic_demo": cfg.synthetic_demo,
                "retention_days": cfg.retention_days,
                "rate_limit_per_minute": cfg.rate_limit_per_minute,
                "cors_origins": cfg.resolved_cors_origins(),
                "gemini_key_configured": bool((cfg.gemini_api_key or "").strip()),
                "groq_key_configured": bool((cfg.groq_api_key or "").strip()),
                "llm_provider_mode": cfg.llm_provider_mode,
                "offline_fallback": cfg.llm_offline_fallback,
            },
            "users": users_list,
            "audit_logs": audit_rows,
        }

    # ------------------------------------------------------------------
    # AI Assistant (controlled conversational layer over the handlers above)
    # ------------------------------------------------------------------
    @router.post("/assistant/chat", response_model=AssistantChatResponse)
    def assistant_chat(payload: AssistantChatRequest, request: Request) -> AssistantChatResponse:
        user = _auth(request)

        def _requirement(requirement_id: str) -> dict[str, Any]:
            for item in list_requirements(request).get("items", []):
                if item["requirement_id"] == requirement_id:
                    return dict(item)
            raise HTTPException(status_code=404, detail=f"Requirement '{requirement_id}' not found.")

        def _shortlist(requirement_id: str) -> dict[str, Any]:
            res = run_shortlist(ShortlistRequest(requirement_id=requirement_id), request)
            if isinstance(res, JSONResponse):
                body = json.loads(bytes(res.body).decode("utf-8"))
                raise HTTPException(status_code=res.status_code, detail=body.get("error_message") or "Shortlist failed.")
            return res.model_dump(mode="json")

        def _classify(message_id: str | None = None, body: str | None = None) -> dict[str, Any]:
            _auth(request, ("admin", "recruiter"))
            agent = InboxAgent(db_path=_db(), prompts_dir=cfg.resolved_prompts_dir(), settings=cfg)
            try:
                if message_id:
                    res, _ = agent.triage_by_id(message_id, persist=False)
                else:
                    msg = InboxMessage(
                        message_id=f"ASSIST-{uuid.uuid4().hex[:6].upper()}",
                        channel="email",
                        from_type="student",
                        from_id="assistant-preview",
                        received_at=datetime.now(UTC),
                        body=body or "",
                    )
                    res, _ = agent.triage_message(msg, persist=False)
            except MessageNotFoundError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
            return res.model_dump(mode="json")

        def _eval_or_none() -> dict[str, Any] | None:
            try:
                return get_latest_evaluation(request)
            except HTTPException:
                return None

        tools: dict[str, Any] = {
            "get_recruitment_overview": lambda: dashboard_summary(request, requirement_id=None).model_dump(mode="json"),
            "get_candidate_profile": lambda candidate_id: get_candidate_detail(candidate_id, request),
            "get_requirement": _requirement,
            "list_requirements": lambda: list_requirements(request),
            "extract_requirement": lambda requirement_text: parse_requirement(
                RequirementParseRequest(requirement_text=requirement_text), request
            ),
            "generate_shortlist": _shortlist,
            "list_shortlist_runs": lambda: list_shortlists(request),
            "inspect_shortlist_run": lambda run_id: get_shortlist_run(run_id, request),
            "get_pending_reviews": lambda: list_review_queue(request, reason_filter="", severity=""),
            "list_inbox_messages": lambda handoff_only=None: list_inbox_messages(
                request, category="", channel="", handoff_only=handoff_only, limit=200
            ),
            "classify_inbox_message": _classify,
            "get_evaluation_results": _eval_or_none,
            "get_release_gate_status": _eval_or_none,
            "get_provider_health": lambda: ai_providers_health(request),
            "get_ai_telemetry": lambda: ai_telemetry(request, limit=200),
            "record_review_decision": lambda candidate_id, decision, explanation: record_review_decision(
                candidate_id,
                ReviewDecisionRequest(decision=decision, explanation=explanation),
                request,
            ).model_dump(mode="json"),
        }
        llm_router = LLMRouter.from_settings(
            _load_effective_ai_settings(_db(), cfg),
            fallback_factory=mock_assistant_factory,
            telemetry=telemetry,
        )
        engine = AssistantEngine(
            tools=tools,
            user_role=user.role,
            llm_answer=build_llm_answer(llm_router, cfg.resolved_prompts_dir(), _corr(request)),
        )
        resp = engine.handle(payload)
        # Trace retained in the audit log: intent, tools, provider, cost. Never the message text.
        append_audit_log(
            _db(),
            actor_email=user.email,
            actor_role=user.role,
            action="assistant.chat",
            resource_type="assistant",
            resource_id=resp.request_id,
            outcome=resp.intent,
            correlation_id=_corr(request),
            details={
                "tools": [f"{c.tool}:{c.status}" for c in resp.tool_calls],
                "provider": resp.provider_used,
                "tokens": resp.total_tokens,
                "cost_usd": resp.estimated_cost_usd,
                "latency_ms": resp.latency_ms,
                "confirmed_action": payload.confirm_action.tool if payload.confirm_action else None,
            },
        )
        return resp

    # ------------------------------------------------------------------
    # AI Voice Assistant (Groq Whisper STT + Groq Orpheus TTS)
    # ------------------------------------------------------------------
    voice_service = GroqVoiceService(cfg)

    @router.get("/voice/health", response_model=VoiceHealthResponse)
    def voice_health(request: Request) -> VoiceHealthResponse:
        _auth(request)
        return voice_service.health()

    @router.post("/voice/transcribe", response_model=VoiceTranscriptionResponse)
    async def voice_transcribe(
        request: Request,
        file: UploadFile = File(...),
    ) -> VoiceTranscriptionResponse:
        _auth(request)
        try:
            audio_bytes = await file.read()
            return await voice_service.transcribe(
                audio_bytes=audio_bytes,
                filename=file.filename or "speech.webm",
                content_type=file.content_type or "audio/webm",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Speech transcription failed: {exc}"
            ) from exc

    @router.post("/voice/transcribe-json", response_model=VoiceTranscriptionResponse)
    async def voice_transcribe_json(
        payload: VoiceTranscriptionJsonRequest,
        request: Request,
    ) -> VoiceTranscriptionResponse:
        _auth(request)
        try:
            raw_b64 = payload.audio_base64
            if "," in raw_b64:
                raw_b64 = raw_b64.split(",", 1)[1]
            audio_bytes = base64.b64decode(raw_b64)
            return await voice_service.transcribe(
                audio_bytes=audio_bytes,
                filename=payload.filename or "speech.webm",
                content_type=payload.content_type or "audio/webm",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Speech transcription failed: {exc}"
            ) from exc

    @router.post("/voice/speak")
    async def voice_speak(
        payload: VoiceSynthesisRequest,
        request: Request,
    ) -> Response:
        _auth(request)
        try:
            audio_bytes, media_type = await voice_service.synthesize(payload)
            ext = "wav" if "wav" in (media_type or "") else (media_type or "audio").split("/")[-1]
            return Response(
                content=audio_bytes,
                media_type=media_type,
                headers={
                    "Cache-Control": "no-cache",
                    "Content-Disposition": f"inline; filename=speech.{ext}",
                },
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"Speech synthesis failed: {exc}"
            ) from exc

    return router
