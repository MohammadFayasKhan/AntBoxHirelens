"""Deterministic, evidence-grounded candidate ranking service.

Default scoring weights (configurable engineering assumptions, not AntBox-supplied):
- Must-have demonstrated technical evidence : 65%
- Nice-to-have demonstrated technical evidence : 25%
- Career sprint performance (cohort-median fallback if missing) : 10%

Only skills supported by project or internship/experience evidence receive credit.
Skills listed solely under ``SKILLS`` never earn demonstrated-experience credit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

import duckdb

from app.models.profiles import DEMONSTRATED_SECTIONS, ResumeProfile
from app.models.shortlist import (
    EvidenceCitation,
    NormalizedRequirement,
    RankedCandidate,
    ScoreBreakdown,
    ShortlistReason,
)
from app.services.llm_client import canonicalize_skill

DEFAULT_MUST_HAVE_WEIGHT = 0.65
DEFAULT_NICE_TO_HAVE_WEIGHT = 0.25
DEFAULT_SPRINT_WEIGHT = 0.10
DEFAULT_MAX_SHORTLIST = 10
FALLBACK_COHORT_MEDIAN_SPRINT = 50.0

# Explicit matching aliases for phrased/composite skills appearing in partner briefs.
# Matching still requires verified evidence in projects or experience sections.
COMPOSITE_SKILL_RULES: dict[str, dict[str, object]] = {
    "llm apis (gemini/openai)": {
        "canonical_names": frozenset({"llm apis (gemini/openai)", "gemini", "openai", "llm"}),
        "summary_patterns": (re.compile(r"\b(?:gemini|openai|llm\s+apis?)\b", re.IGNORECASE),),
    },
    "llm evals": {
        "canonical_names": frozenset({"llm evals"}),
        "summary_patterns": (re.compile(r"\b(?:llm\s+)?evals?\b", re.IGNORECASE),),
    },
    "tool calling": {
        "canonical_names": frozenset({"tool calling"}),
        "summary_patterns": (
            re.compile(r"\b(?:tool|function)[\s-]call(?:ing|s)?\b", re.IGNORECASE),
        ),
    },
}


@dataclass(frozen=True)
class RankingConfig:
    """Configurable weights and limits for deterministic candidate scoring."""

    must_have_weight: float = DEFAULT_MUST_HAVE_WEIGHT
    nice_to_have_weight: float = DEFAULT_NICE_TO_HAVE_WEIGHT
    sprint_weight: float = DEFAULT_SPRINT_WEIGHT
    max_candidates: int = DEFAULT_MAX_SHORTLIST

    def __post_init__(self) -> None:
        total = self.must_have_weight + self.nice_to_have_weight + self.sprint_weight
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"Ranking weights must sum to 1.0 (got {total:.4f})")
        if not (1 <= self.max_candidates <= DEFAULT_MAX_SHORTLIST):
            raise ValueError("max_candidates must be between 1 and 10")


def _find_demonstrated_skill_citation(
    profile: ResumeProfile,
    req_skill: str,
) -> EvidenceCitation | None:
    """Return an exact verified citation if ``req_skill`` is demonstrated in work/projects."""
    req_key = req_skill.strip().lower()
    req_canonical_lower = canonicalize_skill(req_skill).lower()
    rule = COMPOSITE_SKILL_RULES.get(req_key)

    # 1. Check demonstrated SkillEvidence spans strictly from projects/experience.
    allowed_canonicals = {req_key, req_canonical_lower}
    if rule is not None:
        allowed_canonicals |= set(rule["canonical_names"])  # type: ignore[arg-type]

    for skill in profile.skills:
        if not skill.is_demonstrated:
            continue
        if skill.canonical_name.lower() in allowed_canonicals or skill.skill_name.lower() in allowed_canonicals:
            for span in skill.evidence_spans:
                if span.evidence_type == "skill_demonstrated" and span.section in DEMONSTRATED_SECTIONS:
                    return EvidenceCitation(
                        candidate_id=profile.candidate_id,
                        source_type="resume",
                        source_id=profile.source_file,
                        claim=f"Demonstrated {req_skill}",
                        quote=span.quote,
                        start_char=span.start_char,
                        end_char=span.end_char,
                        section=span.section,
                        verified=False,
                    )

    # 2. For composite phrased skills (e.g., "LLM evals"), check verified project/internship text.
    if rule is not None:
        patterns: tuple[re.Pattern[str], ...] = rule["summary_patterns"]  # type: ignore[assignment]
        entries = [
            *[(p.evidence, "projects") for p in profile.projects],
            *[(i.evidence, "experience") for i in profile.internships],
        ]
        for evidence, section in entries:
            for pat in patterns:
                if pat.search(evidence.quote):
                    return EvidenceCitation(
                        candidate_id=profile.candidate_id,
                        source_type="resume",
                        source_id=profile.source_file,
                        claim=f"Demonstrated {req_skill}",
                        quote=evidence.quote,
                        start_char=evidence.start_char,
                        end_char=evidence.end_char,
                        section=section,
                        verified=False,
                    )

    return None


def _build_candidate_reasons(
    profile: ResumeProfile,
    must_citations: list[tuple[str, EvidenceCitation]],
    nice_citations: list[tuple[str, EvidenceCitation]],
    sprint_row: tuple[str, int, str] | None,
) -> list[ShortlistReason]:
    """Build concise, strictly evidence-backed reasons for a ranked candidate."""
    reasons: list[ShortlistReason] = []

    for skill_name, citation in must_citations:
        reasons.append(
            ShortlistReason(
                summary=f"Demonstrated must-have skill '{skill_name}' in {citation.section}.",
                reason_type="must_have_skill",
                citations=[citation],
            )
        )

    for skill_name, citation in nice_citations:
        reasons.append(
            ShortlistReason(
                summary=f"Demonstrated nice-to-have skill '{skill_name}' in {citation.section}.",
                reason_type="nice_to_have_skill",
                citations=[citation],
            )
        )

    # Include strongest project/internship evidence if no skill matched yet or for context.
    if profile.internships:
        intern = profile.internships[0]
        reasons.append(
            ShortlistReason(
                summary=f"Internship/experience: {intern.role} at {intern.organization}.",
                reason_type="internship",
                citations=[
                    EvidenceCitation(
                        candidate_id=profile.candidate_id,
                        source_type="resume",
                        source_id=profile.source_file,
                        claim=f"Experience: {intern.role}",
                        quote=intern.evidence.quote,
                        start_char=intern.evidence.start_char,
                        end_char=intern.evidence.end_char,
                        section=intern.evidence.section,
                        verified=False,
                    )
                ],
            )
        )
    elif not reasons and profile.projects:
        proj = profile.projects[0]
        reasons.append(
            ShortlistReason(
                summary=f"Project evidence: {proj.title}.",
                reason_type="project",
                citations=[
                    EvidenceCitation(
                        candidate_id=profile.candidate_id,
                        source_type="resume",
                        source_id=profile.source_file,
                        claim=f"Project: {proj.title}",
                        quote=proj.evidence.quote,
                        start_char=proj.evidence.start_char,
                        end_char=proj.evidence.end_char,
                        section=proj.evidence.section,
                        verified=False,
                    )
                ],
            )
        )

    if sprint_row is not None:
        sprint_name, sprint_score, reviewer_note = sprint_row
        if reviewer_note:
            reasons.append(
                ShortlistReason(
                    summary=f"{sprint_name} score {sprint_score}/100.",
                    reason_type="career_sprint",
                    citations=[
                        EvidenceCitation(
                            candidate_id=profile.candidate_id,
                            source_type="sprint_note",
                            source_id=f"sprints:{profile.candidate_id}",
                            claim=f"Career sprint score {sprint_score}/100",
                            quote=reviewer_note,
                            start_char=0,
                            end_char=len(reviewer_note),
                            section="sprint_reviewer_note",
                            verified=False,
                        )
                    ],
                )
            )

    return reasons


def rank_eligible_candidates(
    con: duckdb.DuckDBPyConnection,
    requirement: NormalizedRequirement,
    eligible_candidate_ids: list[str],
    *,
    config: RankingConfig | None = None,
    max_candidates: int | None = None,
) -> tuple[list[RankedCandidate], dict[str, str]]:
    """Rank eligible candidates deterministically and return up to ``max_candidates``.

    Returns ``(ranked_candidates, sprint_notes_by_candidate)`` so the groundedness
    validator can independently re-verify every ``sprint_note`` citation.
    """
    if not eligible_candidate_ids:
        return [], {}

    cfg = config if config is not None else RankingConfig()
    limit = min(max_candidates if max_candidates is not None else cfg.max_candidates, DEFAULT_MAX_SHORTLIST)

    # Cohort median sprint score used neutrally when a candidate has no sprint record.
    median_row = con.execute("SELECT MEDIAN(score) FROM sprints").fetchone()
    cohort_median = (
        float(median_row[0]) if median_row is not None and median_row[0] is not None else FALLBACK_COHORT_MEDIAN_SPRINT
    )

    placeholders = ", ".join(["?"] * len(eligible_candidate_ids))
    rows = con.execute(
        f"""
        SELECT
            c.candidate_id,
            c.batch,
            c.city,
            c.available_from,
            p.effective_cgpa,
            p.profile_json,
            s.sprint,
            s.score,
            s.reviewer_note,
            COALESCE(inj.has_injection, FALSE) AS prompt_injection_flagged
        FROM candidates c
        JOIN resume_profiles p ON c.candidate_id = p.candidate_id
        LEFT JOIN sprints s ON c.candidate_id = s.candidate_id
        LEFT JOIN (
            SELECT DISTINCT candidate_id, TRUE AS has_injection
            FROM profile_quality_flags
            WHERE flag_code = 'prompt_injection_detected'
        ) inj ON c.candidate_id = inj.candidate_id
        WHERE c.candidate_id IN ({placeholders})
        ORDER BY c.candidate_id ASC
        """,
        eligible_candidate_ids,
    ).fetchall()

    must_skills = requirement.must_have_skills
    nice_skills = requirement.nice_to_have_skills
    scored_entries: list[tuple[tuple[object, ...], RankedCandidate]] = []
    sprint_notes_by_candidate: dict[str, str] = {}

    for row in rows:
        (
            candidate_id,
            batch,
            city,
            available_from,
            effective_cgpa,
            profile_json,
            sprint_name,
            sprint_score,
            reviewer_note,
            prompt_injection_flagged,
        ) = row

        profile = ResumeProfile.model_validate(json.loads(profile_json))

        must_hits: list[tuple[str, EvidenceCitation]] = []
        for skill in must_skills:
            cit = _find_demonstrated_skill_citation(profile, skill)
            if cit is not None:
                must_hits.append((skill, cit))

        nice_hits: list[tuple[str, EvidenceCitation]] = []
        for skill in nice_skills:
            cit = _find_demonstrated_skill_citation(profile, skill)
            if cit is not None:
                nice_hits.append((skill, cit))

        must_norm = (len(must_hits) / len(must_skills)) if must_skills else 1.0
        nice_norm = (len(nice_hits) / len(nice_skills)) if nice_skills else 0.0

        if sprint_score is not None:
            sprint_raw: int | None = int(sprint_score)
            sprint_norm = sprint_raw / 100.0
            used_median = False
            sprint_note_str = str(reviewer_note or "")
            sprint_notes_by_candidate[str(candidate_id)] = sprint_note_str
            sprint_tuple: tuple[str, int, str] | None = (
                str(sprint_name or "Career sprint"),
                sprint_raw,
                sprint_note_str,
            )
        else:
            sprint_raw = None
            sprint_norm = cohort_median / 100.0
            used_median = True
            sprint_tuple = None

        total_score = (
            cfg.must_have_weight * must_norm
            + cfg.nice_to_have_weight * nice_norm
            + cfg.sprint_weight * sprint_norm
        )

        breakdown = ScoreBreakdown(
            must_have_score=round(must_norm, 6),
            must_have_weight=cfg.must_have_weight,
            must_have_matched=[name for name, _ in must_hits],
            must_have_total=len(must_skills),
            nice_to_have_score=round(nice_norm, 6),
            nice_to_have_weight=cfg.nice_to_have_weight,
            nice_to_have_matched=[name for name, _ in nice_hits],
            nice_to_have_total=len(nice_skills),
            sprint_score_normalized=round(sprint_norm, 6),
            sprint_weight=cfg.sprint_weight,
            sprint_raw_score=sprint_raw,
            sprint_used_cohort_median=used_median,
            cohort_median_sprint_score=round(cohort_median, 2),
            total_score=round(total_score, 6),
        )

        reasons = _build_candidate_reasons(profile, must_hits, nice_hits, sprint_tuple)

        # Deterministic tie-breaking ending with candidate_id ascending.
        sort_key = (
            -round(total_score, 6),
            -round(must_norm, 6),
            -len(must_hits),
            -round(nice_norm, 6),
            -round(float(effective_cgpa), 4),
            -round(sprint_norm, 6),
            str(candidate_id),
        )

        candidate_obj = RankedCandidate(
            rank=1,  # Assigned sequentially after sorting below.
            candidate_id=str(candidate_id),
            effective_cgpa=float(effective_cgpa),
            batch=int(batch),
            city=str(city),
            available_from=available_from,
            score_breakdown=breakdown,
            reasons=reasons,
            prompt_injection_flagged=bool(prompt_injection_flagged),
        )
        scored_entries.append((sort_key, candidate_obj))

    scored_entries.sort(key=lambda item: item[0])
    top_ranked: list[RankedCandidate] = []
    for idx, (_, cand) in enumerate(scored_entries[:limit], start=1):
        top_ranked.append(cand.model_copy(update={"rank": idx}))

    return top_ranked, sprint_notes_by_candidate
