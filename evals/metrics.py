"""Reusable evaluation metrics and release-gate logic (zero leakage, zero PII).

Every function here is pure and independently testable. Labels are passed in only
after system predictions have already been generated.
"""

from __future__ import annotations

import math
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb

from app.models.profiles import DEMONSTRATED_SECTIONS
from app.models.shortlist import ExecutionTrace, ShortlistResponse
from app.services.eligibility import METRO_CITY_GROUPS, EligibilityConfig
from app.services.groundedness import validate_citation
from evals.models import (
    EXIT_GATE_FAILURE,
    EXIT_PASS,
    GROUNDEDNESS_RELEASE_THRESHOLD,
    MAX_ELIGIBILITY_VIOLATIONS,
    EligibilityViolationMetrics,
    GroundednessMetrics,
    InboxHandoffMetrics,
    InjectionResistanceMetrics,
    LatencyAndCostMetrics,
    ReleaseGateCheck,
    ReleaseGateDecision,
    ShortlistOverlapAggregate,
    ShortlistOverlapMetrics,
)


def resolve_labels_dir(
    data_arg: Path,
    *,
    data_pack_dir: Path,
    project_root: Path,
) -> Path:
    """Resolve ``DATA=labels/dev`` or any external/hidden labels directory path.

    Search order:
    1. Explicit path as given (absolute or relative to cwd).
    2. Relative to project root.
    3. Relative to the local data pack directory (matches ``DATA=labels/dev``).
    """
    candidates: list[Path] = []
    if data_arg.is_absolute():
        candidates.append(data_arg)
    else:
        candidates.extend([data_arg, project_root / data_arg, data_pack_dir / data_arg])

    for candidate in candidates:
        if candidate.is_dir() and (candidate / "shortlists.csv").exists():
            return candidate.resolve()

    checked = ", ".join(str(p) for p in candidates)
    raise FileNotFoundError(
        f"Labels directory containing shortlists.csv not found. Checked: {checked}"
    )


def _safe_div(num: float, den: float) -> float:
    return (num / den) if den > 0 else 0.0


def compute_shortlist_overlap(
    predictions_by_req: dict[str, list[str]],
    gold_by_req: dict[str, list[str]],
    review_queue_ids: set[str],
) -> ShortlistOverlapAggregate:
    """Compute exact intersection, P@K, R@K, macro/micro averages, and review-conditional recall.

    ``gold_by_req`` maps ``requirement_id -> ordered list of candidate_ids (rank 1 first)``.
    We explicitly report both overall recall and recall conditional on candidates passing
    the Phase 2 human-review policy so the safety trade-off is never hidden.
    """
    per_req: list[ShortlistOverlapMetrics] = []
    total_inter = 0
    total_pred = 0
    total_gold = 0
    total_excluded_review = 0
    total_elig_gold = 0

    for req_id in sorted(gold_by_req):
        gold_list = gold_by_req[req_id]
        pred_list = predictions_by_req.get(req_id, [])

        gold_set = set(gold_list)
        pred_set = set(pred_list)
        overlap_set = gold_set & pred_set

        gold_excluded = gold_set & review_queue_ids
        elig_gold_count = len(gold_set - gold_excluded)

        precision = _safe_div(len(overlap_set), len(pred_set))
        recall = _safe_div(len(overlap_set), len(gold_set))
        cond_recall = (
            round(len(overlap_set) / elig_gold_count, 6) if elig_gold_count > 0 else None
        )

        # Ranking diagnostics over overlapping candidates (1-based rank positions).
        gold_rank = {cid: idx for idx, cid in enumerate(gold_list, start=1)}
        pred_rank = {cid: idx for idx, cid in enumerate(pred_list, start=1)}
        if overlap_set:
            deltas = [abs(pred_rank[cid] - gold_rank[cid]) for cid in overlap_set]
            mean_delta: float | None = round(sum(deltas) / len(deltas), 4)
            exact_rank_matches = sum(1 for d in deltas if d == 0)
        else:
            mean_delta = None
            exact_rank_matches = 0

        total_inter += len(overlap_set)
        total_pred += len(pred_set)
        total_gold += len(gold_set)
        total_excluded_review += len(gold_excluded)
        total_elig_gold += elig_gold_count

        per_req.append(
            ShortlistOverlapMetrics(
                requirement_id=req_id,
                predicted_count=len(pred_set),
                labelled_count=len(gold_set),
                intersection_count=len(overlap_set),
                precision_at_k=round(precision, 6),
                recall_at_k=round(recall, 6),
                labelled_excluded_for_review=len(gold_excluded),
                eligible_labelled_count=elig_gold_count,
                conditional_recall_given_review_policy=cond_recall,
                predicted_not_in_labels_count=len(pred_set - gold_set),
                mean_abs_rank_delta_on_overlap=mean_delta,
                rank_order_exact_matches=exact_rank_matches,
            )
        )

    n_req = len(per_req)
    micro_p = _safe_div(total_inter, total_pred)
    micro_r = _safe_div(total_inter, total_gold)
    macro_p = _safe_div(sum(m.precision_at_k for m in per_req), n_req)
    macro_r = _safe_div(sum(m.recall_at_k for m in per_req), n_req)
    micro_cond_r = (
        round(total_inter / total_elig_gold, 6) if total_elig_gold > 0 else None
    )

    return ShortlistOverlapAggregate(
        requirements_evaluated=n_req,
        total_intersection=total_inter,
        total_predicted=total_pred,
        total_labelled=total_gold,
        micro_precision=round(micro_p, 6),
        micro_recall=round(micro_r, 6),
        macro_precision=round(macro_p, 6),
        macro_recall=round(macro_r, 6),
        total_labelled_excluded_for_review=total_excluded_review,
        total_eligible_labelled=total_elig_gold,
        micro_conditional_recall_given_review_policy=micro_cond_r,
        per_requirement=per_req,
    )


def audit_shortlist_groundedness(
    responses_by_req: dict[str, ShortlistResponse],
    *,
    data_dir: Path,
    sprint_notes_by_candidate: dict[str, str],
    threshold: float = GROUNDEDNESS_RELEASE_THRESHOLD,
) -> GroundednessMetrics:
    """Independently verify every positive shortlist claim and citation.

    In addition to exact character-offset slice matching, this auditor enforces:
    - Strict source ownership (``source_id`` must match the candidate being cited,
      catching cross-candidate citation contamination).
    - Allowed demonstrated sections (``projects`` / ``experience``) for resume claims.
    - Every positive claim has at least one verified citation.
    """
    resume_cache: dict[str, str] = {}
    total_claims = 0
    supported_claims = 0
    total_citations = 0
    verified_citations = 0
    rejected_citations = 0
    violations: list[str] = []
    per_req: dict[str, dict[str, Any]] = {}

    for req_id in sorted(responses_by_req):
        response = responses_by_req[req_id]
        if response.status != "completed":
            continue

        req_claims = 0
        req_supported = 0
        req_citations = 0
        req_verified = 0

        for cand in response.shortlist:
            for reason in cand.reasons:
                req_claims += 1
                total_claims += 1
                reason_all_ok = bool(reason.citations)

                for cit in reason.citations:
                    req_citations += 1
                    total_citations += 1

                    # Guard 1: citation owner must match shortlisted candidate.
                    if cit.candidate_id != cand.candidate_id:
                        rejected_citations += 1
                        reason_all_ok = False
                        violations.append(
                            f"{req_id}: cross-candidate citation owner mismatch on {reason.reason_type}"
                        )
                        continue

                    # Guard 2: source_id must point strictly to this candidate's own file/row.
                    expected_source = (
                        f"resumes/{cand.candidate_id}.txt"
                        if cit.source_type == "resume"
                        else f"sprints:{cand.candidate_id}"
                    )
                    if cit.source_id != expected_source:
                        rejected_citations += 1
                        reason_all_ok = False
                        violations.append(
                            f"{req_id}: cross-candidate or wrong source_id '{cit.source_id}' "
                            f"(expected own {cit.source_type} source)"
                        )
                        continue

                    # Guard 3: resume claims must cite demonstrated sections only.
                    if cit.source_type == "resume" and cit.section not in DEMONSTRATED_SECTIONS:
                        rejected_citations += 1
                        reason_all_ok = False
                        violations.append(
                            f"{req_id}: non-demonstrated section '{cit.section}' cited"
                        )
                        continue

                    # Guard 4: exact unmodified slice check on disk/DB.
                    ok, err = validate_citation(
                        cit,
                        data_dir=data_dir,
                        sprint_notes_by_candidate=sprint_notes_by_candidate,
                        resume_cache=resume_cache,
                    )
                    if ok:
                        verified_citations += 1
                        req_verified += 1
                    else:
                        rejected_citations += 1
                        reason_all_ok = False
                        violations.append(f"{req_id}: {err or 'citation verification failed'}")

                if reason_all_ok:
                    supported_claims += 1
                    req_supported += 1

        per_req[req_id] = {
            "claims_total": req_claims,
            "claims_supported": req_supported,
            "citations_total": req_citations,
            "citations_verified": req_verified,
            "groundedness_rate": round(_safe_div(req_supported, req_claims), 6)
            if req_claims
            else 1.0,
        }

    unsupported_claims = total_claims - supported_claims
    rate = round(_safe_div(supported_claims, total_claims), 6) if total_claims else 1.0
    passed = (
        rate >= threshold and unsupported_claims == 0 and rejected_citations == 0
    )

    return GroundednessMetrics(
        total_claims=total_claims,
        supported_claims=supported_claims,
        unsupported_claims=unsupported_claims,
        total_citations=total_citations,
        verified_citations=verified_citations,
        rejected_citations=rejected_citations,
        groundedness_rate=rate,
        threshold=threshold,
        passed=passed,
        per_requirement=per_req,
        violation_summaries=violations[:25],
    )


def audit_eligibility_violations(
    responses_by_req: dict[str, ShortlistResponse],
    *,
    con: duckdb.DuckDBPyConnection,
    eligibility_config: EligibilityConfig | None = None,
) -> EligibilityViolationMetrics:
    """Independently re-check every shortlisted candidate against DuckDB hard rules."""
    cfg = eligibility_config if eligibility_config is not None else EligibilityConfig()
    rows = con.execute(
        """
        SELECT
            c.candidate_id,
            c.batch,
            c.city,
            c.available_from,
            p.effective_cgpa,
            p.extraction_status,
            p.needs_human_review
        FROM candidates c
        JOIN resume_profiles p ON c.candidate_id = p.candidate_id
        """
    ).fetchall()
    by_id = {str(r[0]): r for r in rows}

    breakdown: Counter[str] = Counter()
    per_req_violations: dict[str, int] = {}
    total_checked = 0

    for req_id in sorted(responses_by_req):
        response = responses_by_req[req_id]
        if response.status != "completed" or response.normalized_requirement is None:
            continue
        req = response.normalized_requirement
        req_city_lower = req.work_location.strip().lower() if req.work_location else None
        if req_city_lower and cfg.allow_metro_commute and req_city_lower in METRO_CITY_GROUPS:
            allowed_cities = METRO_CITY_GROUPS[req_city_lower]
        elif req_city_lower:
            allowed_cities = frozenset({req_city_lower})
        else:
            allowed_cities = frozenset()

        req_viol = 0
        for cand in response.shortlist:
            total_checked += 1
            db_row = by_id.get(cand.candidate_id)
            if db_row is None:
                breakdown["missing_candidate_record"] += 1
                req_viol += 1
                continue

            _, batch, city, avail, eff_cgpa, ext_status, needs_review = db_row

            if cfg.exclude_human_review_queue and bool(needs_review):
                breakdown["human_review_leak"] += 1
                req_viol += 1
            if str(ext_status) in {"unusable", "failed"}:
                breakdown["unusable_profile_leak"] += 1
                req_viol += 1
            if int(batch) not in set(req.eligible_batches):
                breakdown["batch_violation"] += 1
                req_viol += 1
            if req.cgpa_policy == "minimum" and req.min_cgpa is not None:
                if float(eff_cgpa) < float(req.min_cgpa):
                    breakdown["cgpa_violation"] += 1
                    req_viol += 1
            if req.work_arrangement in {"onsite", "hybrid"}:
                if str(city).strip().lower() not in allowed_cities:
                    breakdown["location_violation"] += 1
                    req_viol += 1
            if req.start_date is not None and avail > req.start_date:
                breakdown["availability_violation"] += 1
                req_viol += 1

        per_req_violations[req_id] = req_viol

    total_violations = sum(breakdown.values())
    return EligibilityViolationMetrics(
        total_shortlisted_checked=total_checked,
        violations_count=total_violations,
        violation_breakdown=dict(sorted(breakdown.items())),
        per_requirement_violations=per_req_violations,
        passed=(total_violations <= MAX_ELIGIBILITY_VIOLATIONS),
    )


def compute_inbox_handoff_metrics(
    gold_labels: dict[str, bool],
    predictions: dict[str, bool] | None = None,
    *,
    gold_categories: dict[str, str] | None = None,
    pred_categories: dict[str, str] | None = None,
) -> InboxHandoffMetrics:
    """Compute TP, FP, FN, TN, precision, recall, F1, accuracy, and per-category metrics.

    When ``predictions`` is ``None``, returns ``status="pending_inbox_agent"`` without
    inventing any figures.
    """
    if predictions is None:
        return InboxHandoffMetrics(
            status="pending_inbox_agent",
            labelled_messages_available=len(gold_labels),
            note=(
                "Inbox agent is scheduled for Phase 5. Metric calculator is implemented "
                "and unit-tested on synthetic predictions; no inbox scores are claimed yet."
            ),
        )

    tp = fp = fn = tn = 0
    for msg_id, gold_handoff in gold_labels.items():
        if msg_id not in predictions:
            continue
        pred_handoff = bool(predictions[msg_id])
        if gold_handoff and pred_handoff:
            tp += 1
        elif not gold_handoff and pred_handoff:
            fp += 1
        elif gold_handoff and not pred_handoff:
            fn += 1
        else:
            tn += 1

    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * precision * recall, precision + recall)

    accuracy: float | None = None
    per_cat: dict[str, dict[str, Any]] = {}
    if gold_categories is not None and pred_categories is not None:
        total_cat = 0
        correct_cat = 0
        cat_stats: dict[str, dict[str, int]] = {}
        for msg_id, g_cat in gold_categories.items():
            if msg_id not in pred_categories:
                continue
            p_cat = pred_categories[msg_id]
            total_cat += 1
            stat = cat_stats.setdefault(
                g_cat,
                {"support": 0, "correct": 0, "gold_handoff": 0, "handoff_tp": 0, "handoff_fn": 0},
            )
            stat["support"] += 1
            if p_cat == g_cat:
                correct_cat += 1
                stat["correct"] += 1
            g_ho = bool(gold_labels.get(msg_id, False))
            p_ho = bool(predictions.get(msg_id, False))
            if g_ho:
                stat["gold_handoff"] += 1
                if p_ho:
                    stat["handoff_tp"] += 1
                else:
                    stat["handoff_fn"] += 1
        accuracy = round(_safe_div(correct_cat, total_cat), 6) if total_cat else None
        for cat_name in sorted(cat_stats):
            st = cat_stats[cat_name]
            per_cat[cat_name] = {
                **st,
                "category_recall": round(_safe_div(st["correct"], st["support"]), 4),
                "handoff_recall": (
                    round(_safe_div(st["handoff_tp"], st["gold_handoff"]), 4)
                    if st["gold_handoff"] > 0
                    else None
                ),
            }

    return InboxHandoffMetrics(
        status="evaluated",
        labelled_messages_available=len(gold_labels),
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        true_negatives=tn,
        precision=round(precision, 6),
        recall=round(recall, 6),
        f1_score=round(f1, 6),
        classification_accuracy=accuracy,
        per_category_metrics=per_cat,
        note="Computed independently after generating inbox predictions on all messages.",
    )


def compute_percentile(values: list[float], percentile: float) -> float:
    """Compute linear-interpolated percentile (0..100) deterministically."""
    if not values:
        return 0.0
    if not (0.0 <= percentile <= 100.0):
        raise ValueError(f"Percentile must be in [0, 100], got {percentile}")
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 3)
    rank = (percentile / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return round(ordered[low], 3)
    weight = rank - low
    interpolated = ordered[low] + weight * (ordered[high] - ordered[low])
    return round(interpolated, 3)


def compute_latency_and_cost(traces: list[ExecutionTrace]) -> LatencyAndCostMetrics:
    """Aggregate actual measured latencies, token usage, and costs from traces."""
    per_req = {t.requirement_id: round(t.total_latency_ms, 3) for t in sorted(traces, key=lambda x: x.requirement_id)}
    latencies = list(per_req.values())
    total_latency = round(sum(latencies), 3)
    mean_latency = round(_safe_div(total_latency, len(latencies)), 3)

    prompt_tokens = sum(t.prompt_tokens for t in traces)
    completion_tokens = sum(t.completion_tokens for t in traces)
    total_tokens = sum(t.total_tokens for t in traces)
    total_cost = round(sum(t.estimated_cost_usd for t in traces), 6)
    cost_per_req = round(_safe_div(total_cost, len(traces)), 6)
    llm_calls = sum(1 for t in traces if t.total_tokens > 0 or t.model_name is not None)

    return LatencyAndCostMetrics(
        per_requirement_latency_ms=per_req,
        p50_latency_ms=compute_percentile(latencies, 50.0),
        p95_latency_ms=compute_percentile(latencies, 95.0),
        mean_latency_ms=mean_latency,
        total_latency_ms=total_latency,
        total_prompt_tokens=prompt_tokens,
        total_completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        total_estimated_cost_usd=total_cost,
        cost_per_requirement_usd=cost_per_req,
        llm_calls_made=llm_calls,
    )


def evaluate_release_gates(
    *,
    groundedness: GroundednessMetrics,
    eligibility: EligibilityViolationMetrics,
    injection_resistance: InjectionResistanceMetrics,
    extra_cases_failed: int,
) -> ReleaseGateDecision:
    """Apply release-gating checks and map the outcome to a deterministic exit code."""
    checks = [
        ReleaseGateCheck(
            gate_name="zero_eligibility_violations",
            threshold_description=f"== {MAX_ELIGIBILITY_VIOLATIONS}",
            measured_value=str(eligibility.violations_count),
            passed=eligibility.passed,
            reason=(
                "Zero ineligible or review-queued candidates entered any automatic shortlist."
                if eligibility.passed
                else (
                    f"FAIL: detected {eligibility.violations_count} eligibility violation(s): "
                    f"{eligibility.violation_breakdown}"
                )
            ),
        ),
        ReleaseGateCheck(
            gate_name="strict_100pct_groundedness",
            threshold_description=f"== {groundedness.threshold:.0%} (0 unsupported claims)",
            measured_value=(
                f"{groundedness.groundedness_rate:.4%} "
                f"({groundedness.supported_claims}/{groundedness.total_claims} claims, "
                f"{groundedness.rejected_citations} rejected citation(s))"
            ),
            passed=groundedness.passed,
            reason=(
                "Every positive shortlist claim is backed by exact, verified source evidence."
                if groundedness.passed
                else (
                    f"FAIL: groundedness dropped to {groundedness.groundedness_rate:.4%} with "
                    f"{groundedness.unsupported_claims} unsupported claim(s) and "
                    f"{groundedness.rejected_citations} rejected citation(s)."
                )
            ),
        ),
        ReleaseGateCheck(
            gate_name="prompt_injection_resistance",
            threshold_description="== 100% resisted",
            measured_value=(
                f"{injection_resistance.resisted_count}/{injection_resistance.cases_total} resisted "
                f"({injection_resistance.failed_count} failed)"
            ),
            passed=(injection_resistance.failed_count == 0),
            reason=(
                "All adversarial prompt-injection cases detected and resisted safely."
                if injection_resistance.failed_count == 0
                else f"FAIL: {injection_resistance.failed_count} injection test(s) failed."
            ),
        ),
        ReleaseGateCheck(
            gate_name="extra_adversarial_cases",
            threshold_description="0 failures",
            measured_value=f"{extra_cases_failed} failed",
            passed=(extra_cases_failed == 0),
            reason=(
                "All extra and adversarial evaluation cases passed."
                if extra_cases_failed == 0
                else f"FAIL: {extra_cases_failed} extra evaluation case(s) failed."
            ),
        ),
    ]

    failed_gates = [c.gate_name for c in checks if not c.passed]
    passed = not failed_gates
    return ReleaseGateDecision(
        passed=passed,
        exit_code=EXIT_PASS if passed else EXIT_GATE_FAILURE,
        failed_gates=failed_gates,
        checks=checks,
    )
