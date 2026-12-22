"""Deterministic hard-eligibility filter backed by DuckDB SQL.

Per the assignment brief, hard eligibility (batch, effective CGPA, location, and
availability) runs strictly in SQL/code before any ranking or LLM step. Profiles
routed to the Phase 2 human review queue are excluded from automatic shortlisting,
while prompt-injection warnings alone never cause automatic disqualification.
"""

from __future__ import annotations

from dataclasses import dataclass

import duckdb

from app.models.shortlist import EligibilityDecision, NormalizedRequirement

# Twin-city metro area equivalence observed in the dataset's hiring-team decisions
# (Bhubaneswar and Cuttack form a single commuting region). Keep this toggleable so
# callers and tests can also enforce strict exact-city matching.
METRO_CITY_GROUPS: dict[str, frozenset[str]] = {
    "bhubaneswar": frozenset({"bhubaneswar", "cuttack"}),
}


@dataclass(frozen=True)
class EligibilityConfig:
    """Configurable switches for deterministic eligibility evaluation."""

    allow_metro_commute: bool = True
    exclude_human_review_queue: bool = True


def _allowed_cities(required_city: str | None, allow_metro_commute: bool) -> frozenset[str]:
    if not required_city:
        return frozenset()
    city_lower = required_city.strip().lower()
    if allow_metro_commute and city_lower in METRO_CITY_GROUPS:
        return METRO_CITY_GROUPS[city_lower]
    return frozenset({city_lower})


def evaluate_hard_eligibility(
    con: duckdb.DuckDBPyConnection,
    requirement: NormalizedRequirement,
    config: EligibilityConfig | None = None,
) -> tuple[list[str], list[EligibilityDecision]]:
    """Evaluate every candidate against hard rules in deterministic order.

    Returns ``(eligible_candidate_ids, all_decisions)``. Raises ``ValueError`` if
    called with a requirement that still requires clarification, preventing silent
    guesses on contradictory or incomplete rules.
    """
    if requirement.needs_clarification:
        raise ValueError(
            f"Cannot evaluate eligibility for unresolved requirement "
            f"{requirement.requirement_id}: {requirement.unresolved_rule}"
        )

    cfg = config if config is not None else EligibilityConfig()
    allowed_cities = _allowed_cities(requirement.work_location, cfg.allow_metro_commute)
    eligible_batches = set(requirement.eligible_batches)

    # Pull all candidate + profile + prompt-injection flag data in one ordered SQL read.
    rows = con.execute(
        """
        SELECT
            c.candidate_id,
            c.batch,
            c.city,
            c.available_from,
            p.form_cgpa,
            p.resume_cgpa,
            p.effective_cgpa,
            p.extraction_status,
            p.needs_human_review,
            COALESCE(inj.has_injection, FALSE) AS prompt_injection_flagged
        FROM candidates c
        JOIN resume_profiles p ON c.candidate_id = p.candidate_id
        LEFT JOIN (
            SELECT DISTINCT candidate_id, TRUE AS has_injection
            FROM profile_quality_flags
            WHERE flag_code = 'prompt_injection_detected'
        ) inj ON c.candidate_id = inj.candidate_id
        ORDER BY c.candidate_id ASC
        """
    ).fetchall()

    eligible_ids: list[str] = []
    decisions: list[EligibilityDecision] = []

    for row in rows:
        (
            candidate_id,
            batch,
            city,
            available_from,
            form_cgpa,
            resume_cgpa,
            effective_cgpa,
            extraction_status,
            needs_human_review,
            prompt_injection_flagged,
        ) = row

        reasons: list[str] = []

        # 1. Human review / unusable profile gate
        excluded_for_review = bool(
            cfg.exclude_human_review_queue
            and (needs_human_review or extraction_status in {"unusable", "failed"})
        )
        if excluded_for_review:
            reasons.append("excluded_human_review_required")

        # 2. Graduation batch check
        batch_passed = int(batch) in eligible_batches
        if not batch_passed:
            reasons.append(f"batch_not_eligible:{batch}")

        # 3. Effective CGPA check (already min(form_cgpa, resume_cgpa) from Phase 2)
        if requirement.cgpa_policy == "no_filter" or requirement.min_cgpa is None:
            cgpa_passed = True
        else:
            cgpa_passed = float(effective_cgpa) >= float(requirement.min_cgpa)
        if not cgpa_passed:
            reasons.append(
                f"cgpa_below_minimum:{float(effective_cgpa):.2f}<{float(requirement.min_cgpa):.2f}"
            )

        # 4. Work arrangement / location check (remote never restricts city)
        if requirement.work_arrangement == "remote":
            location_passed = True
        elif requirement.work_arrangement in {"onsite", "hybrid"}:
            location_passed = str(city).strip().lower() in allowed_cities
        else:
            location_passed = False
        if not location_passed:
            reasons.append(f"location_mismatch:{city}")

        # 5. Joining-date availability check
        if requirement.start_date is None:
            availability_passed = False
        else:
            availability_passed = available_from <= requirement.start_date
        if not availability_passed:
            reasons.append(
                f"available_too_late:{available_from.isoformat()}>{requirement.start_date.isoformat()}"
                if requirement.start_date is not None
                else "missing_start_date"
            )

        # Note: prompt_injection_flagged is preserved on the decision object for auditability,
        # but intentionally NEVER appended to rejection_reasons.
        is_eligible = (
            not excluded_for_review
            and batch_passed
            and cgpa_passed
            and location_passed
            and availability_passed
        )
        if is_eligible:
            eligible_ids.append(str(candidate_id))

        decisions.append(
            EligibilityDecision(
                candidate_id=str(candidate_id),
                is_eligible=is_eligible,
                excluded_for_review=excluded_for_review,
                batch_passed=batch_passed,
                cgpa_passed=cgpa_passed,
                location_passed=location_passed,
                availability_passed=availability_passed,
                form_cgpa=float(form_cgpa),
                resume_cgpa=float(resume_cgpa) if resume_cgpa is not None else None,
                effective_cgpa=float(effective_cgpa),
                missing_resume_cgpa=resume_cgpa is None,
                prompt_injection_flagged=bool(prompt_injection_flagged),
                rejection_reasons=reasons,
            )
        )

    return eligible_ids, decisions
