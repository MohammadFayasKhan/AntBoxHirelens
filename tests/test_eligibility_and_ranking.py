"""Unit tests for deterministic hard eligibility and evidence-based ranking."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from app.database.duckdb_store import initialize_schema
from app.database.profile_store import initialize_profile_schema
from app.models.profiles import (
    CGPAEvidence,
    EvidenceSpan,
    ProcessingMetadata,
    ResumeProfile,
    SkillEvidence,
)
from app.services.eligibility import EligibilityConfig, evaluate_hard_eligibility
from app.services.ranking import RankingConfig, rank_eligible_candidates
from app.services.requirements import parse_requirement_document


def _seed_synthetic_db(db_path: Path) -> duckdb.DuckDBPyConnection:
    """Create a synthetic DuckDB covering every boundary and adversarial rule."""
    con = duckdb.connect(str(db_path))
    initialize_schema(con)
    initialize_profile_schema(con)

    # Candidate specs: (id, batch, form_cgpa, resume_cgpa, city, avail, review, inj, skills, sprint)
    # skills: list of (name, is_demo, quote, start, end, section)
    specs = [
        # C01: Clean perfect match, Bhubaneswar, sprint 90
        (
            "C01", 2028, 8.0, 8.0, "Bhubaneswar", date(2027, 1, 1), False, False,
            [("Python", True, "Python", 0, 6, "projects"), ("FastAPI", True, "FastAPI", 7, 14, "projects")],
            ("AI sprint", 90, "Strong FastAPI service."),
        ),
        # C02: Twin-city Cuttack (passes with metro commute, fails strict exact city), missing sprint
        (
            "C02", 2028, 7.5, 7.5, "Cuttack", date(2027, 1, 11), False, False,
            [("Python", True, "Python", 0, 6, "projects"), ("Docker", True, "Docker", 7, 13, "projects")],
            None,
        ),
        # C03: CGPA mismatch: form=8.5, resume=7.2 -> effective=7.2 -> fails 7.5 cutoff!
        (
            "C03", 2028, 8.5, 7.2, "Bhubaneswar", date(2027, 1, 1), False, False,
            [("Python", True, "Python", 0, 6, "projects")],
            ("Backend sprint", 80, "Good code."),
        ),
        # C04: Missing resume CGPA (falls back to form 7.8) + prompt injection flag (MUST NOT disqualify!)
        (
            "C04", 2028, 7.8, None, "Bhubaneswar", date(2027, 1, 1), False, True,
            [("Python", True, "Python", 0, 6, "projects"), ("FastAPI", False, "FastAPI", 7, 14, "skills")],
            ("Backend sprint", 60, "Decent delivery."),
        ),
        # C05: Needs human review -> MUST be excluded even with strong skills
        (
            "C05", 2028, 9.2, 9.2, "Bhubaneswar", date(2027, 1, 1), True, False,
            [("Python", True, "Python", 0, 6, "projects"), ("FastAPI", True, "FastAPI", 7, 14, "projects")],
            ("Backend sprint", 95, "Top sprint."),
        ),
        # C06: Wrong batch (2027 vs 2028)
        (
            "C06", 2027, 8.5, 8.5, "Bhubaneswar", date(2027, 1, 1), False, False,
            [("Python", True, "Python", 0, 6, "projects")],
            None,
        ),
        # C07: Available too late (2027-01-20 > 2027-01-11)
        (
            "C07", 2028, 8.5, 8.5, "Bhubaneswar", date(2027, 1, 20), False, False,
            [("Python", True, "Python", 0, 6, "projects")],
            None,
        ),
        # C08: Different city (Pune) - eligible for remote, ineligible for onsite Bhubaneswar
        (
            "C08", 2028, 8.5, 8.5, "Pune", date(2027, 1, 1), False, False,
            [("Python", True, "Python", 0, 6, "projects"), ("FastAPI", True, "FastAPI", 7, 14, "projects")],
            ("Backend sprint", 40, "Needs tests."),
        ),
    ]

    for idx, (cid, batch, f_cgpa, r_cgpa, city, avail, review, inj, sks, spr) in enumerate(specs, start=1):
        con.execute(
            "INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [cid, f"User {cid}", "Univ", "B.Tech", batch, f_cgpa, city, avail, "Backend", '["Backend"]', f"{cid.lower()}@example.test", idx],
        )
        eff_cgpa = min(f_cgpa, r_cgpa) if r_cgpa is not None else f_cgpa
        mismatch = r_cgpa is not None and abs(f_cgpa - r_cgpa) > 1e-6
        skill_models = []
        for s_name, is_demo, quote, sc, ec, sec in sks:
            ev = EvidenceSpan(
                quote=quote,
                start_char=sc,
                end_char=ec,
                section=sec,
                evidence_type="skill_demonstrated" if is_demo else "skill_listed",
                confidence=0.9,
            )
            skill_models.append(
                SkillEvidence(
                    skill_name=s_name,
                    canonical_name=s_name,
                    is_demonstrated=is_demo,
                    listed_in_skills_section=(sec == "skills"),
                    demonstrated_in_sections=[sec] if is_demo else [],
                    evidence_spans=[ev],
                    confidence=0.9,
                )
            )
        profile = ResumeProfile(
            candidate_id=cid,
            source_file=f"resumes/{cid}.txt",
            source_sha256="a" * 64,
            extraction_status="extracted",
            skills=skill_models,
            cgpa=CGPAEvidence(
                form_cgpa=f_cgpa,
                resume_cgpa=r_cgpa,
                effective_cgpa=eff_cgpa,
                has_mismatch=mismatch,
                abs_diff=round(abs(f_cgpa - r_cgpa), 4) if mismatch else None,
                confidence=0.9,
            ),
            overall_confidence=0.85,
            needs_human_review=review,
            processing=ProcessingMetadata(
                provider_name="mock",
                model_name="test",
                prompt_version="v1.0.0",
                prompt_sha256="b" * 64,
                processed_at=datetime.now(UTC),
                latency_ms=1.0,
                llm_called=True,
                pii_redacted_for_llm=True,
                evidence_spans_total=len(skill_models),
                evidence_spans_verified=len(skill_models),
                evidence_spans_rejected=0,
            ),
        )
        con.execute(
            "INSERT INTO resume_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                cid, f"resumes/{cid}.txt", "a" * 64, "2.0.0", "extracted",
                f_cgpa, r_cgpa, eff_cgpa, mismatch, len(skill_models),
                sum(1 for s in skill_models if s.is_demonstrated), 0, 0, 0,
                0.85, True, review, "[]", json.dumps(profile.model_dump(mode="json")),
                "mock", "test", "v1.0.0", "r" * 64,
            ],
        )
        if inj:
            con.execute(
                "INSERT INTO profile_quality_flags VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [cid, 0, "prompt_injection_detected", "warning", False, "flagged", None, None, None],
            )
        if spr is not None:
            con.execute(
                "INSERT INTO sprints VALUES (?, ?, ?, ?, ?)",
                [cid, spr[0], spr[1], spr[2], idx],
            )
    return con


def test_eligibility_rules_and_prompt_injection_neutrality(tmp_path: Path) -> None:
    con = _seed_synthetic_db(tmp_path / "elig.duckdb")
    try:
        onsite_req = parse_requirement_document(
            requirement_id="SYN-ON",
            raw_text=(
                "# Backend Intern\n"
                "Must have: Python, FastAPI\n"
                "Nice to have: Docker\n"
                "Batch 2028. Minimum CGPA 7.5.\n"
                "On site in Bhubaneswar.\n"
                "Start date: 11 January 2027.\n"
            ),
            doc_type="inline",
        )
        eligible, decisions = evaluate_hard_eligibility(
            con, onsite_req, EligibilityConfig(allow_metro_commute=True)
        )
        by_id = {d.candidate_id: d for d in decisions}

        # C01 (clean), C02 (Cuttack twin-city), C04 (missing resume CGPA + injection flag!) pass.
        assert set(eligible) == {"C01", "C02", "C04"}
        assert by_id["C04"].missing_resume_cgpa is True
        assert by_id["C04"].prompt_injection_flagged is True
        assert by_id["C04"].is_eligible is True

        # Specific exclusions verified.
        assert by_id["C03"].cgpa_passed is False and by_id["C03"].effective_cgpa == 7.2
        assert by_id["C05"].excluded_for_review is True and by_id["C05"].is_eligible is False
        assert by_id["C06"].batch_passed is False
        assert by_id["C07"].availability_passed is False
        assert by_id["C08"].location_passed is False

        # Strict exact-city mode excludes Cuttack.
        strict_eligible, _ = evaluate_hard_eligibility(
            con, onsite_req, EligibilityConfig(allow_metro_commute=False)
        )
        assert set(strict_eligible) == {"C01", "C04"}

        # Remote requirement includes Pune (C08).
        remote_req = parse_requirement_document(
            requirement_id="SYN-REM",
            raw_text=(
                "# Backend Intern\n"
                "Must have: Python, FastAPI\n"
                "Nice to have: Docker\n"
                "Batch 2028. Minimum CGPA 7.5.\n"
                "Work remote.\n"
                "Start date: 11 January 2027.\n"
            ),
            doc_type="inline",
        )
        remote_eligible, _ = evaluate_hard_eligibility(con, remote_req)
        assert "C08" in remote_eligible
    finally:
        con.close()


def test_ranking_demonstrated_only_cohort_median_and_determinism(tmp_path: Path) -> None:
    con = _seed_synthetic_db(tmp_path / "rank.duckdb")
    try:
        req = parse_requirement_document(
            requirement_id="SYN-RANK",
            raw_text=(
                "# Backend Intern\n"
                "Must have: Python, FastAPI\n"
                "Nice to have: Docker\n"
                "Batch 2028. Minimum CGPA 7.5.\n"
                "Work remote.\n"
                "Start date: 11 January 2027.\n"
            ),
            doc_type="inline",
        )
        eligible, _ = evaluate_hard_eligibility(con, req)
        ranked_1, _ = rank_eligible_candidates(con, req, eligible, config=RankingConfig())
        ranked_2, _ = rank_eligible_candidates(con, req, eligible, config=RankingConfig())
        assert [c.candidate_id for c in ranked_1] == [c.candidate_id for c in ranked_2]

        by_id = {c.candidate_id: c for c in ranked_1}
        # C01 has BOTH Python & FastAPI demonstrated + sprint 90 -> rank #1.
        assert ranked_1[0].candidate_id == "C01"
        # C04 has FastAPI ONLY in SKILLS -> MUST NOT receive demonstrated credit for FastAPI!
        assert by_id["C04"].score_breakdown.must_have_matched == ["Python"]
        # C02 has NO sprint record -> must receive neutral cohort median (80.0 across [40,60,80,90,95]).
        assert by_id["C02"].score_breakdown.sprint_used_cohort_median is True
        assert by_id["C02"].score_breakdown.sprint_raw_score is None
        assert by_id["C02"].score_breakdown.cohort_median_sprint_score == 80.0
    finally:
        con.close()


def test_ranking_enforces_top_10_cap(tmp_path: Path) -> None:
    con = _seed_synthetic_db(tmp_path / "cap.duckdb")
    try:
        # Insert 12 extra eligible candidates
        for n in range(1, 13):
            cid = f"EX{n:02d}"
            con.execute(
                "INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [cid, f"Extra {n}", "Univ", "B.Tech", 2028, 8.0, "Pune", date(2027, 1, 1), "AI", '["AI"]', f"{cid.lower()}@example.test", 100 + n],
            )
            prof = ResumeProfile(
                candidate_id=cid,
                source_file=f"resumes/{cid}.txt",
                source_sha256="c" * 64,
                extraction_status="extracted",
                cgpa=CGPAEvidence(form_cgpa=8.0, resume_cgpa=8.0, effective_cgpa=8.0, has_mismatch=False, abs_diff=0.0, confidence=0.9),
                overall_confidence=0.9,
                needs_human_review=False,
                processing=ProcessingMetadata(
                    provider_name="mock", model_name="test", prompt_version="v1.0.0",
                    prompt_sha256="d" * 64, processed_at=datetime.now(UTC), latency_ms=1.0,
                    llm_called=True, pii_redacted_for_llm=True,
                    evidence_spans_total=0, evidence_spans_verified=0, evidence_spans_rejected=0,
                ),
            )
            con.execute(
                "INSERT INTO resume_profiles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [cid, f"resumes/{cid}.txt", "c" * 64, "2.0.0", "extracted", 8.0, 8.0, 8.0, False, 0, 0, 0, 0, 0, 0.9, True, False, "[]", json.dumps(prof.model_dump(mode="json")), "mock", "test", "v1.0.0", "r" * 64],
            )
        req = parse_requirement_document(
            requirement_id="SYN-CAP",
            raw_text="# Role\nMust have: Python\nBatch 2028. CGPA 7.0+. Work remote. Start 11 January 2027.\n",
            doc_type="inline",
        )
        eligible, _ = evaluate_hard_eligibility(con, req)
        assert len(eligible) > 10
        ranked, _ = rank_eligible_candidates(con, req, eligible)
        assert len(ranked) == 10
    finally:
        con.close()
