"""Tests for Phase 2 Pydantic v2 profile schemas and business-rule invariants."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.models.profiles import CGPAEvidence, EvidenceSpan, SkillEvidence


def test_evidence_span_enforces_exact_offset_length() -> None:
    span = EvidenceSpan(
        quote="Python",
        start_char=10,
        end_char=16,
        section="skills",
        evidence_type="skill_listed",
        confidence=0.9,
        line_id="L002",
    )
    assert span.verify_against("0123456789Python rocks")
    assert not span.verify_against("0123456789Java   rocks")

    with pytest.raises(ValidationError, match="must equal len\\(quote\\)"):
        EvidenceSpan(
            quote="Python",
            start_char=10,
            end_char=18,
            section="skills",
            evidence_type="skill_listed",
            confidence=0.9,
        )

    with pytest.raises(ValidationError):
        EvidenceSpan(
            quote="Python",
            start_char=10,
            end_char=10,
            section="skills",
            evidence_type="skill_listed",
            confidence=0.9,
        )


def test_skill_evidence_requires_project_or_experience_span_when_demonstrated() -> None:
    listed_span = EvidenceSpan(
        quote="Docker",
        start_char=0,
        end_char=6,
        section="skills",
        evidence_type="skill_listed",
        confidence=0.85,
    )
    # Listed-only is valid when is_demonstrated=False.
    skill_listed = SkillEvidence(
        skill_name="Docker",
        canonical_name="Docker",
        is_demonstrated=False,
        listed_in_skills_section=True,
        demonstrated_in_sections=[],
        evidence_spans=[listed_span],
        confidence=0.85,
    )
    assert not skill_listed.is_demonstrated

    # Claiming is_demonstrated=True with only a skills-section span must fail validation.
    with pytest.raises(ValidationError, match="is_demonstrated=True requires"):
        SkillEvidence(
            skill_name="Docker",
            canonical_name="Docker",
            is_demonstrated=True,
            listed_in_skills_section=True,
            demonstrated_in_sections=["skills"],
            evidence_spans=[listed_span],
            confidence=0.85,
        )

    demo_span = EvidenceSpan(
        quote="Docker",
        start_char=20,
        end_char=26,
        section="projects",
        evidence_type="skill_demonstrated",
        confidence=0.92,
    )
    skill_demo = SkillEvidence(
        skill_name="Docker",
        canonical_name="Docker",
        is_demonstrated=True,
        listed_in_skills_section=True,
        demonstrated_in_sections=["projects"],
        evidence_spans=[listed_span, demo_span],
        confidence=0.92,
    )
    assert skill_demo.is_demonstrated


def test_cgpa_evidence_enforces_lower_effective_value() -> None:
    ok = CGPAEvidence(
        form_cgpa=8.1,
        resume_cgpa=8.8,
        effective_cgpa=8.1,
        has_mismatch=True,
        abs_diff=0.7,
        confidence=0.65,
    )
    assert ok.effective_cgpa == 8.1

    # Missing resume CGPA falls back cleanly to form CGPA.
    missing = CGPAEvidence(
        form_cgpa=7.9,
        resume_cgpa=None,
        effective_cgpa=7.9,
        has_mismatch=False,
        abs_diff=None,
        confidence=0.85,
    )
    assert missing.effective_cgpa == 7.9

    # Rejects picking the higher CGPA when values disagree.
    with pytest.raises(ValidationError, match="must equal min"):
        CGPAEvidence(
            form_cgpa=8.1,
            resume_cgpa=8.8,
            effective_cgpa=8.8,
            has_mismatch=True,
            abs_diff=0.7,
            confidence=0.65,
        )
