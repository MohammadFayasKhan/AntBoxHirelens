"""Tests for parsing all 8 requirements, contradictions, missing fields, and provenance."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.ingestion.parsers import parse_requirement_docs
from app.services.requirements import parse_requirement_document


def _load_real_reqs(real_data_dir: Path) -> dict[str, tuple[str, str, str]]:
    docs, malformed = parse_requirement_docs(real_data_dir / "requirements")
    assert malformed == []
    return {d.requirement_id: (d.filename, d.doc_type, d.raw_text) for d in docs}


def test_parse_all_eight_real_requirements_and_clause_offsets(real_data_dir: Path) -> None:
    reqs = _load_real_reqs(real_data_dir)
    assert sorted(reqs) == [f"REQ-0{i}" for i in range(1, 9)]

    parsed = {}
    for req_id, (filename, doc_type, raw_text) in reqs.items():
        norm = parse_requirement_document(
            requirement_id=req_id,
            raw_text=raw_text,
            doc_type=doc_type,  # type: ignore[arg-type]
            source_doc_id=filename,
        )
        # Every stored source clause must slice identically out of the original raw text.
        for clause in norm.source_clauses:
            assert raw_text[clause.start_char : clause.end_char] == clause.quote
        parsed[req_id] = norm

    # REQ-01: JD, clear, remote, batch 2028, CGPA 7.5, start 2027-01-11
    r1 = parsed["REQ-01"]
    assert not r1.needs_clarification
    assert r1.eligible_batches == [2028]
    assert r1.min_cgpa == 7.5
    assert r1.work_arrangement == "remote"
    assert r1.start_date == date(2027, 1, 11)
    assert r1.must_have_skills == ["Python", "FastAPI", "PostgreSQL"]
    assert r1.nice_to_have_skills == ["Docker", "pytest"]

    # REQ-02: Email, onsite Bhubaneswar, batch 2028, CGPA 7.5, start 2027-01-18
    r2 = parsed["REQ-02"]
    assert not r2.needs_clarification
    assert r2.eligible_batches == [2028]
    assert r2.min_cgpa == 7.5
    assert r2.work_arrangement == "onsite"
    assert r2.work_location == "Bhubaneswar"
    assert r2.start_date == date(2027, 1, 18)
    assert "LLM APIs (Gemini/OpenAI)" in r2.must_have_skills
    assert "RAG" in r2.must_have_skills

    # REQ-03: Slack, remote, batch 2027/2028, CGPA 7.0, start 2027-01-18
    r3 = parsed["REQ-03"]
    assert not r3.needs_clarification
    assert r3.eligible_batches == [2027, 2028]
    assert r3.min_cgpa == 7.0
    assert r3.work_arrangement == "remote"
    assert r3.start_date == date(2027, 1, 18)
    assert r3.must_have_skills == ["SQL", "pandas"]
    assert r3.nice_to_have_skills == ["Power BI", "Excel"]

    # REQ-04: Contradicting CGPA policy -> MUST require clarification
    r4 = parsed["REQ-04"]
    assert r4.needs_clarification is True
    assert r4.cgpa_policy == "contradicted"
    assert r4.unresolved_rule == "min_cgpa"
    assert r4.clarifying_question is not None and r4.clarifying_question.endswith("?")
    assert r4.clarifying_question.count("?") == 1
    assert any(c.field_name == "min_cgpa" for c in r4.contradictions)

    # REQ-05: Email, onsite Bhubaneswar, batch 2028, CGPA 7.0, start 2027-01-04
    r5 = parsed["REQ-05"]
    assert not r5.needs_clarification
    assert r5.eligible_batches == [2028]
    assert r5.min_cgpa == 7.0
    assert r5.work_arrangement == "onsite"
    assert r5.work_location == "Bhubaneswar"
    assert r5.start_date == date(2027, 1, 4)
    assert r5.must_have_skills == ["Python", "Selenium"]
    assert r5.nice_to_have_skills == ["pytest", "SQL"]

    # REQ-06: Call transcript, onsite Bhubaneswar vs remote -> MUST require clarification
    r6 = parsed["REQ-06"]
    assert r6.needs_clarification is True
    assert r6.work_arrangement == "contradicted"
    assert r6.unresolved_rule == "work_arrangement"
    assert r6.clarifying_question is not None and r6.clarifying_question.endswith("?")
    assert r6.clarifying_question.count("?") == 1
    assert any(c.field_name == "work_arrangement" for c in r6.contradictions)
    assert r6.start_date == date(2027, 2, 1)
    assert set(r6.must_have_skills) == {"Java", "Spring Boot", "SQL"}

    # REQ-07: Slack, remote, batch 2028, CGPA 8.0, start 2027-01-11
    r7 = parsed["REQ-07"]
    assert not r7.needs_clarification
    assert r7.eligible_batches == [2028]
    assert r7.min_cgpa == 8.0
    assert r7.work_arrangement == "remote"
    assert r7.start_date == date(2027, 1, 11)
    assert r7.must_have_skills == ["Python", "scikit-learn", "pandas"]

    # REQ-08: Email, remote, batch 2027/2028, CGPA 7.0, start 2027-01-04
    r8 = parsed["REQ-08"]
    assert not r8.needs_clarification
    assert r8.eligible_batches == [2027, 2028]
    assert r8.min_cgpa == 7.0
    assert r8.work_arrangement == "remote"
    assert r8.start_date == date(2027, 1, 4)
    assert "LLM APIs (Gemini/OpenAI)" in r8.must_have_skills
    assert "tool calling" in r8.must_have_skills
    assert "SQL" in r8.must_have_skills


def test_missing_critical_fields_trigger_single_clarification_question() -> None:
    incomplete = (
        "# Backend Intern\n"
        "Must have: Python, FastAPI\n"
        "Work remote.\n"
    )
    norm = parse_requirement_document(
        requirement_id="SYN-MISS",
        raw_text=incomplete,
        doc_type="inline",
    )
    assert norm.needs_clarification is True
    assert "eligible_batches" in norm.missing_critical_fields
    assert "min_cgpa" in norm.missing_critical_fields
    assert "start_date" in norm.missing_critical_fields
    assert norm.clarifying_question is not None
    # Exactly one question asked, never guessing missing fields.
    assert norm.clarifying_question.count("?") == 1
    assert norm.min_cgpa is None
    assert norm.start_date is None
    assert norm.eligible_batches == []


def test_conflicting_numeric_cgpa_cutoffs_trigger_clarification() -> None:
    text = (
        "# Data Intern\n"
        "Batch 2028. Minimum CGPA 7.5.\n"
        "Remote ok. Start 11 January 2027.\n"
        "Update: CGPA 8.5 or above.\n"
    )
    norm = parse_requirement_document(requirement_id="SYN-DUP", raw_text=text, doc_type="inline")
    assert norm.needs_clarification is True
    assert norm.cgpa_policy == "contradicted"
    assert norm.unresolved_rule == "min_cgpa"


def test_onsite_shorthand_without_in_detects_remote_contradiction() -> None:
    req = parse_requirement_document(
        requirement_id="SYN-LOC",
        raw_text="# Role\nBatch 2028. CGPA 8.0+. On-site Bhubaneswar. Remote is fine. Start 2027-01-11.\n",
        doc_type="inline",
    )
    assert req.needs_clarification is True
    assert req.work_arrangement == "contradicted"
    assert req.unresolved_rule == "work_arrangement"
    assert req.work_location == "Bhubaneswar"
    assert (req.clarifying_question or "").count("?") == 1
