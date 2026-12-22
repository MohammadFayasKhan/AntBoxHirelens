"""Integration tests for ``/api/v1`` platform endpoints, Auth/RBAC, review decisions, and draft edits."""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.services.auth import DEV_LOCAL_PASSWORD, validate_auth_settings


def _copy_real_db(tmp_path: Path) -> Path:
    db_copy = tmp_path / "platform_test.duckdb"
    shutil.copy2(Path("data/processed/antbox.duckdb"), db_copy)
    return db_copy


def _prod_client(real_data_dir: Path, tmp_path: Path) -> tuple[TestClient, Path]:
    db_copy = _copy_real_db(tmp_path)
    # First seed dev users using dev_local helper on temp copy so prod client tests real RBAC login.
    from app.services.auth import ensure_dev_users_seeded

    ensure_dev_users_seeded(db_copy, Settings(auth_mode="dev_local", db_path=db_copy))
    prod_settings = Settings(
        data_dir=real_data_dir,
        db_path=db_copy,
        prompts_dir=Path("prompts"),
        auth_mode="production",
        auth_secret="a-strong-random-test-secret-over-32-chars!!",
        llm_provider_mode="mock",
    )
    return TestClient(create_app(prod_settings)), db_copy


def _login(client: TestClient, email: str) -> str:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": DEV_LOCAL_PASSWORD})
    assert r.status_code == 200, r.text
    return r.json()["access_token"]


def test_production_mode_rejects_default_secret() -> None:
    with pytest.raises(ValueError, match="ANTBOX_AUTH_SECRET"):
        validate_auth_settings(Settings(auth_mode="production"))


def test_production_rbac_401_403_and_logout_revocation(real_data_dir: Path, tmp_path: Path) -> None:
    client, _ = _prod_client(real_data_dir, tmp_path)

    # Unauthenticated access fails closed with 401
    assert client.get("/api/v1/dashboard/summary").status_code == 401
    assert client.get("/api/v1/candidates").status_code == 401

    rec_tok = _login(client, "recruiter@antbox.local")
    rev_tok = _login(client, "reviewer@antbox.local")
    adm_tok = _login(client, "admin@antbox.local")

    # Recruiter can view dashboard & inbox, CANNOT access admin AI settings or record review decision
    assert (
        client.get(
            "/api/v1/dashboard/summary", headers={"Authorization": f"Bearer {rec_tok}"}
        ).status_code
        == 200
    )
    assert (
        client.get(
            "/api/v1/system/status", headers={"Authorization": f"Bearer {rec_tok}"}
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/v1/ai/settings",
            headers={"Authorization": f"Bearer {rec_tok}"},
            json={"llm_provider_mode": "mock"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/review-queue/S0001/decisions",
            headers={"Authorization": f"Bearer {rec_tok}"},
            json={"decision": "approve_verified", "explanation": "Not allowed for recruiter role."},
        ).status_code
        == 403
    )

    # Reviewer CAN record review decision, CANNOT run shortlist or edit AI settings
    assert (
        client.post(
            "/api/v1/shortlists/run",
            headers={"Authorization": f"Bearer {rev_tok}"},
            json={"requirement_id": "REQ-01"},
        ).status_code
        == 403
    )

    # Admin CAN inspect system status without ever receiving API keys
    sys_resp = client.get("/api/v1/system/status", headers={"Authorization": f"Bearer {adm_tok}"})
    assert sys_resp.status_code == 200
    raw_text = sys_resp.text.lower()
    assert "aizasy" not in raw_text
    assert "gsk_" not in raw_text
    assert sys_resp.json()["configuration"]["gemini_key_configured"] in (True, False)

    # Logout revokes session token immediately
    assert (
        client.post(
            "/api/v1/auth/logout", headers={"Authorization": f"Bearer {rec_tok}"}
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {rec_tok}"}).status_code
        == 401
    )


def test_immutable_review_decision_and_inbox_draft_safety(
    real_data_dir: Path, tmp_path: Path
) -> None:
    client, db_copy = _prod_client(real_data_dir, tmp_path)
    rev_tok = _login(client, "reviewer@antbox.local")
    rec_tok = _login(client, "recruiter@antbox.local")

    # Fetch original form_cgpa from registration data
    before = client.get("/api/v1/candidates/S0001", headers={"Authorization": f"Bearer {rev_tok}"})
    assert before.status_code == 200
    orig_cgpa = before.json()["registration_data"]["form_cgpa"]

    # Record an immutable human verification decision
    dec = client.post(
        "/api/v1/review-queue/S0001/decisions",
        headers={"Authorization": f"Bearer {rev_tok}"},
        json={
            "decision": "approve_verified",
            "explanation": "Verified official university transcript against registration record.",
            "confirmed_cgpa": 8.2,
        },
    )
    assert dec.status_code == 200
    assert dec.json()["reviewer_role"] == "reviewer"

    # Original registration CGPA MUST remain untouched
    after = client.get(
        "/api/v1/candidates/S0001", headers={"Authorization": f"Bearer {rev_tok}"}
    ).json()
    assert after["registration_data"]["form_cgpa"] == orig_cgpa
    assert len(after["manual_review_decisions"]) == 1

    # Draft edit: mandatory handoff message MUST be rejected (400)
    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        handoff_mid = con.execute("SELECT message_id FROM inbox_human_handoffs LIMIT 1").fetchone()[
            0
        ]
        safe_mid = con.execute("SELECT message_id FROM inbox_reply_drafts LIMIT 1").fetchone()[0]
    finally:
        con.close()

    bad = client.put(
        f"/api/v1/inbox/messages/{handoff_mid}/draft",
        headers={"Authorization": f"Bearer {rec_tok}"},
        json={"draft_text": "Sure, we will review this soon."},
    )
    assert bad.status_code == 400

    # Unsafe draft promise on routine message MUST flag safety_checks_passed=False and never auto-send
    unsafe = client.put(
        f"/api/v1/inbox/messages/{safe_mid}/draft",
        headers={"Authorization": f"Bearer {rec_tok}"},
        json={"draft_text": "You are selected and confirmed for 15 January 2027."},
    )
    assert unsafe.status_code == 200
    assert unsafe.json()["safety_checks_passed"] is False
    assert unsafe.json()["auto_sent"] is False
    assert "contains_unconfirmed_selection_or_offer_promise" in unsafe.json()["blocked_reasons"]


def test_ai_settings_endpoint_never_accepts_or_exposes_api_keys(
    real_data_dir: Path, tmp_path: Path
) -> None:
    client, _ = _prod_client(real_data_dir, tmp_path)
    adm_tok = _login(client, "admin@antbox.local")

    # Attempting to sneak an API key fails strict extra="forbid" Pydantic validation (422)
    r_bad = client.patch(
        "/api/v1/ai/settings",
        headers={"Authorization": f"Bearer {adm_tok}"},
        json={"llm_provider_mode": "auto", "gemini_api_key": "secret-should-be-rejected"},
    )
    assert r_bad.status_code == 422

    r_ok = client.patch(
        "/api/v1/ai/settings",
        headers={"Authorization": f"Bearer {adm_tok}"},
        json={
            "llm_provider_mode": "auto",
            "llm_primary_provider": "groq",
            "llm_secondary_provider": "gemini",
            "llm_offline_fallback": True,
            "gemini_model": "gemini-2.5-flash",
            "groq_model": "openai/gpt-oss-120b",
            "llm_max_retries": 1,
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["settings"]["llm_primary_provider"] == "groq"
    assert "api_key" not in r_ok.text.lower()


def test_dashboard_matches_candidate_sorting_and_eval_run_rbac(
    real_data_dir: Path, tmp_path: Path
) -> None:
    client, _ = _prod_client(real_data_dir, tmp_path)
    adm_tok = _login(client, "admin@antbox.local")
    rev_tok = _login(client, "reviewer@antbox.local")

    # Dashboard includes real auto_ready_resumes, top_shortlisted_matches, recent_handoffs
    dash = client.get("/api/v1/dashboard/summary", headers={"Authorization": f"Bearer {adm_tok}"})
    assert dash.status_code == 200
    body = dash.json()
    assert (
        body["auto_ready_resumes"] == body["processed_resumes"] - body["human_review_queue_count"]
    )
    assert 0.0 < body["avg_profile_confidence"] <= 1.0
    assert len(body["top_shortlisted_matches"]) > 0
    assert len(body["recent_handoffs"]) > 0
    # Zero message body / raw email leakage in handoff preview
    for h in body["recent_handoffs"]:
        assert "body" not in h and "email" not in h

    # Candidate sorting descending by effective_cgpa works safely via whitelist
    cands = client.get(
        "/api/v1/candidates?sort_by=effective_cgpa&sort_dir=desc&limit=10",
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert cands.status_code == 200
    cgpas = [item["effective_cgpa"] for item in cands.json()["items"]]
    assert cgpas == sorted(cgpas, reverse=True)

    # Unknown sort_by falls back safely without SQL error
    bad_sort = client.get(
        "/api/v1/candidates?sort_by=DROP_TABLE_USERS&sort_dir=desc&limit=5",
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert bad_sort.status_code == 200

    # Reviewer cannot trigger live evaluation (403)
    r_forbid = client.post(
        "/api/v1/evaluations/run",
        headers={"Authorization": f"Bearer {rev_tok}"},
    )
    assert r_forbid.status_code == 403

    # Admin can trigger real evaluation on labels/dev
    r_eval = client.post(
        "/api/v1/evaluations/run",
        headers={"Authorization": f"Bearer {adm_tok}"},
    )
    assert r_eval.status_code == 200
    ev = r_eval.json()
    assert ev["release_gate"]["passed"] is True
    assert ev["extra_cases_total"] == 60
    # Assert exact backend schema keys consumed by the Evaluation frontend page
    assert "overlap" in ev and ev["overlap"]["total_labelled"] == 39
    assert (
        "eligibility_violations" in ev
        and ev["eligibility_violations"]["total_shortlisted_checked"] == 60
    )
    assert len(ev["release_gate"]["checks"]) >= 4
    assert "extra_cases_results" in ev and len(ev["extra_cases_results"]) == 60
    assert "total_estimated_cost_usd" in ev["latency_and_cost"]


def test_scoped_funnel_location_filter_inbox_reviewed_and_honest_provider_status(
    real_data_dir: Path, tmp_path: Path
) -> None:
    client, db_copy = _prod_client(real_data_dir, tmp_path)
    rec_tok = _login(client, "recruiter@antbox.local")

    # Dashboard funnel scopes to one explicit requirement without summing multiple runs
    d_req = client.get(
        "/api/v1/dashboard/summary?requirement_id=REQ-01",
        headers={"Authorization": f"Bearer {rec_tok}"},
    )
    assert d_req.status_code == 200
    dash = d_req.json()
    assert dash["selected_requirement_id"] == "REQ-01"
    assert dash["funnel_eligible_count"] == dash["eligible_candidates_latest"]
    assert 0 < dash["latest_shortlist_size"] <= 10
    assert len(dash["top_review_reasons"]) <= 3
    assert len(dash["top_shortlisted_matches"]) <= 3

    # Honest provider verification status: configured != live_verified with no telemetry
    ai = client.get(
        "/api/v1/ai/providers/health", headers={"Authorization": f"Bearer {rec_tok}"}
    ).json()
    by_name = {p["provider"]: p for p in ai["providers"]}
    assert by_name["mock"]["verification_status"] == "offline_fallback"
    assert by_name["gemini"]["verification_status"] in (
        "configured_not_tested",
        "unconfigured",
        "live_verified",
    )

    # Candidate location filter returns matching records and metadata options
    cands = client.get(
        "/api/v1/candidates?location=Bengaluru",
        headers={"Authorization": f"Bearer {rec_tok}"},
    )
    assert cands.status_code == 200
    assert cands.json()["total"] > 0
    assert all(item["city"] == "Bengaluru" for item in cands.json()["items"])
    assert "Bengaluru" in cands.json()["available_locations"]
    assert len(cands.json()["available_batches"]) > 0

    # Safe draft can be marked reviewed; mandatory handoff must be rejected (400)
    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        safe_mid = con.execute("SELECT message_id FROM inbox_reply_drafts LIMIT 1").fetchone()[0]
        handoff_mid = con.execute("SELECT message_id FROM inbox_human_handoffs LIMIT 1").fetchone()[
            0
        ]
    finally:
        con.close()

    r_ok = client.post(
        f"/api/v1/inbox/messages/{safe_mid}/reviewed",
        headers={"Authorization": f"Bearer {rec_tok}"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["reviewed"] is True
    assert r_ok.json()["auto_sent"] is False

    r_bad = client.post(
        f"/api/v1/inbox/messages/{handoff_mid}/reviewed",
        headers={"Authorization": f"Bearer {rec_tok}"},
    )
    assert r_bad.status_code == 400


def test_system_status_concurrent_read_only_safety(real_data_dir: Path, tmp_path: Path) -> None:
    """GET /system/status stays read-only so concurrent dashboard/telemetry GETs never fail."""
    from concurrent.futures import ThreadPoolExecutor

    client, _db_copy = _prod_client(real_data_dir, tmp_path)
    admin_tok = _login(client, "admin@antbox.local")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    paths = [
        "/api/v1/system/status",
        "/api/v1/dashboard/summary",
        "/api/v1/ai/telemetry",
        "/api/v1/ai/providers/health",
        "/api/v1/system/status",
    ]
    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(lambda p: client.get(p, headers=headers), paths))

    for path, resp in zip(paths, responses, strict=True):
        assert resp.status_code == 200, f"{path} returned {resp.status_code}: {resp.text}"

    sys_payload = responses[0].json()
    assert sys_payload["database_ready"] is True
    assert "configuration" in sys_payload
    assert "users" in sys_payload
    assert "audit_logs" in sys_payload
