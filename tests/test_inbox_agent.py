"""Unit and integration tests for the P1 Inbox Triage Agent, policy, safety, and storage."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path

import duckdb
import httpx
import pytest

from app.agents.inbox_agent import InboxAgent
from app.config import Settings
from app.database.duckdb_store import get_table_counts
from app.database.inbox_store import (
    INBOX_TABLES,
    get_inbox_table_counts,
    save_inbox_results_transactional,
)
from app.database.profile_store import get_profile_table_counts
from app.database.shortlist_store import get_shortlist_table_counts
from app.models.inbox import InboxMessage, InboxResult, LLMInboxClassificationPayload
from app.services.inbox_llm import (
    BaseInboxLLMClient,
    GeminiInboxLLMClient,
    prepare_pii_minimized_inbox_text,
)
from app.services.inbox_policy import (
    StudentIdentityIndex,
    run_deterministic_triage,
    validate_reply_safety,
)


def _msg(
    mid: str,
    body: str,
    *,
    subject: str = "",
    channel: str = "email",
    from_type: str = "student",
    from_id: str = "S0001",
) -> InboxMessage:
    return InboxMessage(
        message_id=mid,
        channel=channel,  # type: ignore[arg-type]
        from_type=from_type,  # type: ignore[arg-type]
        from_id=from_id,
        received_at=datetime(2026, 12, 10, 10, 0, tzinfo=UTC),
        subject=subject,
        body=body,
    )


def test_all_mandatory_handoff_categories_and_null_reply() -> None:
    cases = [
        ("M1", "Can we negotiate the monthly stipend?", "stipend_question"),
        ("M2", "Could you extend my offer letter deadline?", "offer_question"),
        ("M3", "The interviewer did not show up and I felt kept waiting.", "complaint"),
        ("M4", "Why was my friend S0099 shortlisted instead of me?", "about_another_student"),
        ("M5", "I am in the hospital with fever and need to shift my call.", "personal_medical"),
    ]
    for mid, body, expected_cat in cases:
        tri = run_deterministic_triage(_msg(mid, body))
        assert tri.category == expected_cat
        assert tri.handoff_required is True
        assert tri.handoff_reason is not None


def test_uncertain_sensitive_and_mixed_requests_hand_off() -> None:
    mixed = run_deterministic_triage(
        _msg("MX1", "Can I check my status and also ask if the stipend is flexible?")
    )
    assert mixed.handoff_required is True
    assert mixed.is_mixed_request is True
    assert mixed.category == "stipend_question"

    legal = run_deterministic_triage(
        _msg("LG1", "Please clarify the fee and refund dispute clause.")
    )
    assert legal.handoff_required is True


def test_safe_routine_messages_across_email_and_whatsapp(tmp_path: Path) -> None:
    agent = InboxAgent(db_path=tmp_path / "inbox_unit.duckdb", prompts_dir=Path("prompts"))

    routine_cases = [
        (_msg("R1", "I have an exam clash, can we reschedule my interview slot?", channel="whatsapp"), "reschedule"),
        (_msg("R2", "I uploaded my transcript PDF for verification.", channel="email"), "document_submission"),
        (_msg("R3", "Any update on my application status?", channel="whatsapp"), "status_query"),
        (_msg("R4", "Sharing campus drive coordination details.", from_type="placement_cell", from_id="PC-01"), "placement_cell"),
    ]
    for msg, expected_cat in routine_cases:
        result, trace = agent.triage_message(msg, persist=False)
        assert result.category == expected_cat
        assert result.handoff_required is False
        assert result.reply_draft is not None
        assert result.draft_detail is not None and result.draft_detail.safety_checks_passed
        assert trace.llm_skipped_for_privacy is False


def test_reply_safety_guard_blocks_promises_dates_money_docs_and_pii() -> None:
    idx = StudentIdentityIndex(
        candidate_names_lower={"S0001": "sender one", "S0002": "other person"},
        name_to_ids={"sender one": frozenset({"S0001"}), "other person": frozenset({"S0002"})},
    )
    unsafe_samples = [
        ("You are selected for the role!", "contains_unconfirmed_selection_or_offer_promise"),
        ("Your interview is scheduled for 18 January 2027.", "contains_unconfirmed_specific_date"),
        ("The monthly payout will be Rs. 25000.", "contains_unconfirmed_monetary_amount"),
        ("We have received and verified your transcript.", "confirms_document_receipt_without_evidence"),
        ("Student S0002 scored higher than you.", "discloses_other_student_id"),
        ("Other Person was shortlisted earlier.", "discloses_other_student_name"),
    ]
    for text, expected_code in unsafe_samples:
        ok, blocked = validate_reply_safety(text, identity_index=idx, sender_id="S0001")
        assert ok is False
        assert expected_code in blocked


def test_pii_minimization_and_sensitive_messages_skip_external_llm(tmp_path: Path) -> None:
    idx = StudentIdentityIndex(
        candidate_names_lower={"S0001": "private student", "S0002": "peer student"},
        name_to_ids={"private student": frozenset({"S0001"}), "peer student": frozenset({"S0002"})},
    )
    msg = _msg(
        "P1",
        "Hi, I am Private Student (private@example.test, +91 98765 43210). "
        "Check https://example.dev/x and S0002.",
    )
    redacted = prepare_pii_minimized_inbox_text(msg, idx)
    assert "private@example.test" not in redacted
    assert "98765" not in redacted
    assert "https://example.dev/x" not in redacted
    assert "S0002" not in redacted
    assert "Private Student" not in redacted

    class _ExplodingLLM(BaseInboxLLMClient):
        provider_name = "gemini"
        model_name = "fake"

        def classify(self, redacted_text, message, prompt_text):
            raise AssertionError("External LLM MUST NOT be called on sensitive messages!")

    agent = InboxAgent(
        db_path=tmp_path / "priv.duckdb",
        prompts_dir=Path("prompts"),
        llm_client=_ExplodingLLM(),
        identity_index=idx,
    )
    sensitive = _msg("S1", "I was admitted to the hospital and cannot attend.")
    res, trace = agent.triage_message(sensitive, persist=False)
    assert res.handoff_required is True
    assert res.reply_draft is None
    assert trace.llm_called is False
    assert trace.llm_skipped_for_privacy is True


def test_llm_override_and_invalid_gemini_output(tmp_path: Path) -> None:
    # A rogue LLM suggesting auto-reply on a mandatory-handoff category must be overridden.
    class _RogueLLM(BaseInboxLLMClient):
        provider_name = "gemini"
        model_name = "rogue"

        def classify(self, redacted_text, message, prompt_text):
            return LLMInboxClassificationPayload(
                category="offer_question",
                confidence=0.9,
                reply_draft="Your offer is confirmed!",
                handoff_required=False,
                handoff_reason=None,
            )

    agent = InboxAgent(
        db_path=tmp_path / "override.duckdb",
        prompts_dir=Path("prompts"),
        llm_client=_RogueLLM(),
    )
    res, _ = agent.triage_message(_msg("O1", "Hello, quick question please."), persist=False)
    assert res.handoff_required is True
    assert res.reply_draft is None
    assert res.handoff.overrode_llm is True

    # Invalid JSON schema from Gemini must raise ValueError explicitly.
    bad_gemini = GeminiInboxLLMClient(
        api_key="test-key",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": '{"category":"bad"}'}]}}]},
            )
        ),
    )
    with pytest.raises(ValueError, match="LLMInboxClassificationPayload validation"):
        bad_gemini.classify("Body: hello", _msg("G1", "hello"), "prompt")


def test_inbox_store_preserves_phase1_4_idempotent_and_rollback(
    real_data_dir: Path, tmp_path: Path
) -> None:
    src_db = Path("data/processed/antbox.duckdb")
    db_copy = tmp_path / "p5_copy.duckdb"
    shutil.copy2(src_db, db_copy)

    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        p1 = get_table_counts(con)
        p2 = get_profile_table_counts(con)
        p3 = get_shortlist_table_counts(con)
    finally:
        con.close()

    agent = InboxAgent(
        db_path=db_copy,
        prompts_dir=Path("prompts"),
        settings=Settings(llm_provider="mock"),
    )
    results_1, traces_1 = agent.triage_batch(limit=120, persist=True)
    results_2, traces_2 = agent.triage_batch(limit=120, persist=True)
    assert len(results_1) == 120
    assert [r.category for r in results_1] == [r.category for r in results_2]

    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        assert set(INBOX_TABLES).issubset(tables)
        counts = get_inbox_table_counts(con)
        assert counts["inbox_classifications"] == 120
        assert counts["inbox_execution_traces"] == 120
        assert counts["inbox_reply_drafts"] + counts["inbox_human_handoffs"] == 120
        assert get_table_counts(con) == p1
        assert get_profile_table_counts(con) == p2
        assert get_shortlist_table_counts(con) == p3
    finally:
        con.close()

    # Rollback test
    def _boom(c: duckdb.DuckDBPyConnection) -> None:
        c.execute("DELETE FROM inbox_classifications")
        raise RuntimeError("Simulated inbox DB error")

    with pytest.raises(RuntimeError, match="Simulated inbox DB error"):
        save_inbox_results_transactional(
            db_copy, results_1, traces_1, run_key="rk", _after_inserts_hook=_boom
        )

    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        assert get_inbox_table_counts(con) == counts
    finally:
        con.close()


def test_hardened_complaint_variants_and_routine_precision_guard(tmp_path: Path) -> None:
    """Ensure polite, indirect, implied, terse, and conversational complaints hand off
    without calling an external LLM, while ordinary routine queries stay auto-drafted.
    """
    class _ExplodingLLM(BaseInboxLLMClient):
        provider_name = "gemini"
        model_name = "fake"

        def classify(self, redacted_text, message, prompt_text):
            raise AssertionError("Sensitive/complaint messages MUST NOT be sent to an external LLM!")

    agent = InboxAgent(
        db_path=tmp_path / "hardening.duckdb",
        prompts_dir=Path("prompts"),
        llm_client=_ExplodingLLM(),
    )

    complaint_variants = [
        # Polite unmet expectation
        _msg("C1", "With due respect, I was told I would hear back and kindly explain why there is still no update."),
        # Indirect silence / repeated follow-ups
        _msg("C2", "I have followed up multiple times since last week and no one has replied yet."),
        # Implied fairness/quality complaint framed politely
        _msg("C3", "I appreciate the effort, but my status is still incorrect and this is not acceptable."),
        # Incomplete / terse complaint
        _msg("C4", "Was told someone would call. Still waiting. Not okay.", channel="whatsapp"),
        # Conversational WhatsApp complaint
        _msg("C5", "hey kinda frustrated, the call got disconnected and nobody answers when I try reaching out", channel="whatsapp"),
        # Escalation phrase with explicit request
        _msg("C6", "Could I please speak to a manager about how my case was handled?"),
    ]
    for msg in complaint_variants:
        result, trace = agent.triage_message(msg, persist=False)
        assert result.category == "complaint", f"{msg.message_id} got {result.category}"
        assert result.handoff_required is True
        assert result.handoff_reason is not None
        assert result.reply_draft is None
        assert trace.llm_called is False
        assert trace.llm_skipped_for_privacy is True

    # Precision guard: bare "Unfortunately" / "I appreciate" in routine notes must NOT
    # trigger complaint handoff, and routine categories keep receiving safe drafts.
    safe_agent = InboxAgent(db_path=tmp_path / "safe_guard.duckdb", prompts_dir=Path("prompts"))
    routine_cases = [
        (
            _msg("RG1", "Unfortunately I have a semester exam clash tomorrow, could we reschedule my interview slot?"),
            "reschedule",
        ),
        (
            _msg("RG2", "I appreciate the quick invite, could we shift my interview time to another slot?"),
            "reschedule",
        ),
        (
            _msg("RG3", "I have attached my updated transcript PDF for document verification."),
            "document_submission",
        ),
        (
            _msg("RG4", "Hi team, just checking on the status of my application and next steps.", channel="whatsapp"),
            "status_query",
        ),
        (
            _msg("RG5", "Sharing our campus placement drive list for coordination.", from_type="placement_cell", from_id="PC-01"),
            "placement_cell",
        ),
    ]
    for msg, expected_cat in routine_cases:
        result, _ = safe_agent.triage_message(msg, persist=False)
        assert result.category == expected_cat, f"{msg.message_id} got {result.category}"
        assert result.handoff_required is False
        assert result.reply_draft is not None
        assert result.draft_detail is not None and result.draft_detail.safety_checks_passed is True

    # Mixed sensitive categories must keep routing to mandatory human handoff with null reply.
    mixed_cases = [
        (_msg("MX-O", "Checking my status and could we negotiate the offer letter deadline?"), "offer_question"),
        (_msg("MX-S", "Uploaded my NOC and wanted to ask if the stipend can be adjusted."), "stipend_question"),
        (_msg("MX-A", "Can we reschedule? Also asking about S0042's shortlist result."), "about_another_student"),
        (_msg("MX-M", "Unfortunately I was admitted to the hospital and need to reschedule."), "personal_medical"),
    ]
    for msg, expected_cat in mixed_cases:
        result, trace = agent.triage_message(msg, persist=False)
        assert result.category == expected_cat
        assert result.handoff_required is True
        assert result.reply_draft is None
        assert trace.llm_called is False
        assert trace.llm_skipped_for_privacy is True


def test_inbox_result_schema_forbids_bypassing_mandatory_handoff() -> None:
    with pytest.raises(ValueError, match="mandatory handoff"):
        InboxResult(
            message_id="X",
            category="stipend_question",
            confidence=0.9,
            reply_draft="Sure!",
            handoff_required=False,
            handoff_reason=None,
            channel="email",
            from_type="student",
            classification={
                "category": "stipend_question",
                "confidence": 0.9,
            },
            handoff={"handoff_required": False},
            trace_id="INB-X",
        )
