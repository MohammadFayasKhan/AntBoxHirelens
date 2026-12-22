"""Tests for independent groundedness validation, shortlist agent, and DuckDB traces."""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb

from app.agents.shortlist_agent import ShortlistAgent
from app.database.duckdb_store import get_table_counts
from app.database.profile_store import get_profile_table_counts
from app.database.shortlist_store import SHORTLIST_TABLES, get_shortlist_table_counts
from app.models.shortlist import EvidenceCitation, ShortlistReason, ShortlistRequest
from app.services.groundedness import validate_and_filter_reasons


def test_groundedness_accepts_exact_and_rejects_tampered_or_skills_only(tmp_path: Path) -> None:
    resumes_dir = tmp_path / "resumes"
    resumes_dir.mkdir()
    resume_text = "SKILLS\nPython\nPROJECTS\n- Built REST API with Python.\n"
    (resumes_dir / "T1.txt").write_text(resume_text, encoding="utf-8")

    sprint_notes = {"T1": "Clean tests and clear design."}

    valid_resume = ShortlistReason(
        summary="Python in project.",
        reason_type="must_have_skill",
        citations=[
            EvidenceCitation(
                candidate_id="T1",
                source_type="resume",
                source_id="resumes/T1.txt",
                claim="Demonstrated Python",
                quote="Python",
                start_char=resume_text.rindex("Python"),
                end_char=resume_text.rindex("Python") + len("Python"),
                section="projects",
            )
        ],
    )
    bad_skills_only = ShortlistReason(
        summary="Listed Python only.",
        reason_type="must_have_skill",
        citations=[
            EvidenceCitation(
                candidate_id="T1",
                source_type="resume",
                source_id="resumes/T1.txt",
                claim="Listed Python",
                quote="Python",
                start_char=resume_text.index("Python"),
                end_char=resume_text.index("Python") + len("Python"),
                section="skills",
            )
        ],
    )
    bad_quote = ShortlistReason(
        summary="Hallucinated Rust.",
        reason_type="must_have_skill",
        citations=[
            EvidenceCitation(
                candidate_id="T1",
                source_type="resume",
                source_id="resumes/T1.txt",
                claim="Demonstrated Rust",
                quote="Rust",
                start_char=0,
                end_char=4,
                section="projects",
            )
        ],
    )
    valid_sprint = ShortlistReason(
        summary="Good sprint.",
        reason_type="career_sprint",
        citations=[
            EvidenceCitation(
                candidate_id="T1",
                source_type="sprint_note",
                source_id="sprints:T1",
                claim="Sprint note",
                quote="Clean tests and clear design.",
                start_char=0,
                end_char=len("Clean tests and clear design."),
                section="sprint_reviewer_note",
            )
        ],
    )

    kept, errors = validate_and_filter_reasons(
        [valid_resume, bad_skills_only, bad_quote, valid_sprint],
        data_dir=tmp_path,
        sprint_notes_by_candidate=sprint_notes,
    )
    assert len(kept) == 2
    assert all(cit.verified for r in kept for cit in r.citations)
    assert len(errors) == 4  # 2 rejected citations + 2 dropped unsupported reasons


def test_shortlist_agent_preserves_phase1_phase2_and_persists_traces(
    real_data_dir: Path, tmp_path: Path
) -> None:
    src_db = Path("data/processed/antbox.duckdb")
    if not src_db.exists():
        return
    # Work against an isolated copy so tests never pollute the main DB.
    db_copy = tmp_path / "test_copy.duckdb"
    shutil.copy2(src_db, db_copy)

    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        p1_before = get_table_counts(con)
        p2_before = get_profile_table_counts(con)
        tables_before = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        p3_before = (
            get_shortlist_table_counts(con)
            if set(SHORTLIST_TABLES).issubset(tables_before)
            else {"shortlist_runs": 0, "execution_traces": 0}
        )
    finally:
        con.close()

    agent = ShortlistAgent(db_path=db_copy, data_dir=real_data_dir)

    # 1. Completed run (REQ-01) - also verify idempotency with same run_id
    resp1, trace1 = agent.run(ShortlistRequest(requirement_id="REQ-01"), run_id="T-REQ01")
    resp1_dup, _ = agent.run(ShortlistRequest(requirement_id="REQ-01"), run_id="T-REQ01")
    assert resp1.status == "completed"
    assert [c.candidate_id for c in resp1.shortlist] == [c.candidate_id for c in resp1_dup.shortlist]
    assert 1 <= len(resp1.shortlist) <= 10
    assert trace1.total_tokens == 0
    assert trace1.estimated_cost_usd == 0.0
    assert all(cit.verified for c in resp1.shortlist for r in c.reasons for cit in r.citations)

    # Ensure zero review-required candidates enter shortlist.
    review_ids = {d.candidate_id for d in resp1.eligibility_decisions if d.excluded_for_review}
    assert not (review_ids & {c.candidate_id for c in resp1.shortlist})

    # 2. Clarification run (REQ-04)
    resp4, trace4 = agent.run(ShortlistRequest(requirement_id="REQ-04"), run_id="T-REQ04")
    assert resp4.status == "clarification_required"
    assert resp4.shortlist == []
    assert resp4.unresolved_rule == "min_cgpa"
    assert trace4.status == "clarification_required"

    # 3. Failed run (unknown requirement)
    resp_bad, trace_bad = agent.run(ShortlistRequest(requirement_id="REQ-99"), run_id="T-REQ99")
    assert resp_bad.status == "failed"
    assert resp_bad.error_code == "requirement_not_found"
    assert trace_bad.status == "failed"

    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        assert get_table_counts(con) == p1_before
        assert get_profile_table_counts(con) == p2_before
        tables = {row[0] for row in con.execute("SHOW TABLES").fetchall()}
        assert set(SHORTLIST_TABLES).issubset(tables)
        counts = get_shortlist_table_counts(con)
        assert counts["shortlist_runs"] == p3_before["shortlist_runs"] + 3
        assert counts["execution_traces"] == p3_before["execution_traces"] + 3
    finally:
        con.close()
