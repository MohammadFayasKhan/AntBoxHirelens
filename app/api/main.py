"""FastAPI service exposing health, readiness, legacy Phase 3–5 routes, and ``/api/v1``."""

from __future__ import annotations

import shutil
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import duckdb
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.agents.inbox_agent import InboxAgent, MessageNotFoundError
from app.agents.shortlist_agent import ShortlistAgent
from app.api.v1_routes import build_v1_router
from app.config import Settings, get_project_root, resolve_data_dir
from app.database.platform_store import ensure_platform_tables
from app.models.inbox import (
    InboxBatchRequest,
    InboxBatchResponse,
    InboxResult,
    InboxTriageRequest,
)
from app.models.shortlist import (
    SHORTLIST_SCHEMA_VERSION,
    HealthResponse,
    ShortlistRequest,
    ShortlistResponse,
)
from app.services.auth import ensure_dev_users_seeded, validate_auth_settings
from app.services.llm.telemetry import TelemetryRecorder
from app.services.observability import (
    ObservabilityAndSecurityMiddleware,
    SlidingWindowRateLimiter,
    configure_structured_logging,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create the FastAPI application with configurable paths (test-friendly)."""
    cfg = settings if settings is not None else Settings()
    validate_auth_settings(cfg)
    logger = configure_structured_logging()
    telemetry = TelemetryRecorder(db_path=cfg.resolved_db_path())

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        db_path = cfg.resolved_db_path()
        # In synthetic demo deployments (e.g. Render/Docker), make sure the DB exists even
        # when ANTBOX_DB_PATH points to a fresh path on an ephemeral disk.
        if cfg.synthetic_demo and not db_path.exists():
            prebuilt_demo = get_project_root() / "data" / "demo" / "demo.duckdb"
            try:
                db_path.parent.mkdir(parents=True, exist_ok=True)
                if prebuilt_demo.exists() and prebuilt_demo.resolve() != db_path.resolve():
                    shutil.copy2(prebuilt_demo, db_path)
                    prebuilt_resumes = prebuilt_demo.parent / "resumes"
                    target_resumes = db_path.parent / "resumes"
                    if prebuilt_resumes.exists() and not target_resumes.exists():
                        shutil.copytree(prebuilt_resumes, target_resumes)
                    logger.info(
                        "Copied prebuilt synthetic demo DuckDB from %s to %s",
                        prebuilt_demo,
                        db_path,
                    )
                else:
                    from scripts.seed_synthetic_demo import seed_synthetic_demo_db

                    seed_synthetic_demo_db(db_path, prompts_dir=cfg.resolved_prompts_dir())
                    logger.info("Seeded synthetic demo DuckDB at %s", db_path)
            except Exception as exc:  # pragma: no cover - defensive cloud boot guard
                logger.warning("Unable to auto-seed synthetic demo DB at %s: %s", db_path, exc)

        if db_path.exists():
            ensure_platform_tables(db_path)
            ensure_dev_users_seeded(db_path, cfg)
        logger.info(
            "AntBox Intelligence API starting (auth_mode=%s, demo=%s, db_exists=%s)",
            cfg.auth_mode,
            cfg.synthetic_demo,
            db_path.exists(),
        )
        yield
        logger.info("AntBox Intelligence API shutting down cleanly")

    api = FastAPI(
        title="AntBox Intelligence API",
        version=SHORTLIST_SCHEMA_VERSION,
        description=(
            "Recruitment Intelligence & Operations Platform: deterministic SQL eligibility, "
            "evidence-grounded shortlisting, safe inbox triage, unified Gemini/Groq router, "
            "RBAC human review, and release-gating evaluations."
        ),
        lifespan=lifespan,
    )

    api.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.resolved_cors_origins(),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Correlation-ID"],
    )
    api.add_middleware(
        ObservabilityAndSecurityMiddleware,
        rate_limiter=SlidingWindowRateLimiter(limit_per_minute=cfg.rate_limit_per_minute),
    )

    def _get_shortlist_agent() -> ShortlistAgent:
        data_dir = (
            resolve_data_dir(cfg)
            if (cfg.data_dir or not cfg.synthetic_demo)
            else cfg.resolved_db_path().parent
        )
        return ShortlistAgent(db_path=cfg.resolved_db_path(), data_dir=data_dir)

    def _get_inbox_agent() -> InboxAgent:
        return InboxAgent(
            db_path=cfg.resolved_db_path(),
            prompts_dir=cfg.resolved_prompts_dir(),
            settings=cfg,
        )

    @api.get("/health", response_model=HealthResponse)
    def health() -> HealthResponse:
        db_path = cfg.resolved_db_path()
        if not db_path.exists():
            return HealthResponse(
                status="degraded",
                schema_version=SHORTLIST_SCHEMA_VERSION,
                database_ready=False,
                candidates_count=0,
                profiles_count=0,
                requirements_count=0,
                llm_provider=cfg.llm_provider,
            )

        con = duckdb.connect(str(db_path), read_only=True)
        try:
            tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
            required_ready = {"candidates", "resume_profiles", "requirement_documents"}.issubset(
                tables
            )
            if not required_ready:
                return HealthResponse(
                    status="degraded",
                    schema_version=SHORTLIST_SCHEMA_VERSION,
                    database_ready=False,
                    candidates_count=0,
                    profiles_count=0,
                    requirements_count=0,
                    llm_provider=cfg.llm_provider,
                )
            c_cnt = int(con.execute("SELECT COUNT(*) FROM candidates").fetchone()[0])
            p_cnt = int(con.execute("SELECT COUNT(*) FROM resume_profiles").fetchone()[0])
            r_cnt = int(con.execute("SELECT COUNT(*) FROM requirement_documents").fetchone()[0])
        finally:
            con.close()

        return HealthResponse(
            status="ok",
            schema_version=SHORTLIST_SCHEMA_VERSION,
            database_ready=True,
            candidates_count=c_cnt,
            profiles_count=p_cnt,
            requirements_count=r_cnt,
            llm_provider=cfg.llm_provider,
        )

    @api.get("/ready")
    def ready() -> JSONResponse:
        db_path = cfg.resolved_db_path()
        if not db_path.exists():
            return JSONResponse(
                status_code=503, content={"ready": False, "reason": "database_missing"}
            )
        try:
            con = duckdb.connect(str(db_path), read_only=True)
            try:
                con.execute("SELECT 1").fetchone()
            finally:
                con.close()
        except duckdb.Error:
            return JSONResponse(
                status_code=503, content={"ready": False, "reason": "database_unreadable"}
            )
        return JSONResponse(
            status_code=200, content={"ready": True, "synthetic_demo": cfg.synthetic_demo}
        )

    # Legacy Phase 3–5 endpoints preserved untouched for backwards compatibility.
    @api.post("/shortlist", response_model=ShortlistResponse)
    def shortlist(request: ShortlistRequest) -> ShortlistResponse | JSONResponse:
        agent = _get_shortlist_agent()
        response, _ = agent.run(request)
        if response.status == "failed":
            http_status = 404 if response.error_code == "requirement_not_found" else 500
            return JSONResponse(status_code=http_status, content=response.model_dump(mode="json"))
        return response

    @api.post("/inbox/classify", response_model=InboxResult)
    def classify_inbox_message(request: InboxTriageRequest) -> InboxResult | JSONResponse:
        agent = _get_inbox_agent()
        try:
            if request.message_id is not None:
                result, _ = agent.triage_by_id(request.message_id)
            else:
                assert request.message is not None
                result, _ = agent.triage_message(request.message)
            return result
        except MessageNotFoundError as exc:
            return JSONResponse(
                status_code=404,
                content={"error_code": "message_not_found", "error_message": str(exc)},
            )

    @api.post("/inbox/classify/batch", response_model=InboxBatchResponse)
    def classify_inbox_batch(request: InboxBatchRequest) -> InboxBatchResponse | JSONResponse:
        agent = _get_inbox_agent()
        try:
            results, _ = agent.triage_batch(
                messages=request.messages,
                message_ids=request.message_ids,
                limit=request.limit,
            )
        except MessageNotFoundError as exc:
            return JSONResponse(
                status_code=404,
                content={"error_code": "message_not_found", "error_message": str(exc)},
            )
        handoff_count = sum(1 for r in results if r.handoff_required)
        return InboxBatchResponse(
            total_processed=len(results),
            handoff_count=handoff_count,
            auto_draft_count=len(results) - handoff_count,
            results=results,
        )

    # Mount versioned /api/v1 platform routes.
    api.include_router(build_v1_router(cfg, telemetry))

    # Optionally serve the built React SPA when frontend/dist exists.
    dist_dir = get_project_root() / "frontend" / "dist"
    assets_dir = dist_dir / "assets"
    if dist_dir.exists() and assets_dir.exists():
        api.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @api.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False, response_model=None)
        def spa_fallback(full_path: str) -> FileResponse | JSONResponse:
            if full_path.startswith(("api/", "docs", "redoc", "openapi.json")):
                return JSONResponse(status_code=404, content={"detail": "Not found"})
            candidate_file: Path = (dist_dir / full_path).resolve()
            if (
                full_path
                and candidate_file.is_file()
                and dist_dir.resolve() in candidate_file.parents
            ):
                return FileResponse(str(candidate_file))
            return FileResponse(str(dist_dir / "index.html"))

    return api


app = create_app()
