"""Tests for Phase 4 evaluation metrics, extra cases, reproducibility, and zero-PII reports."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import duckdb

from app.database.duckdb_store import get_table_counts
from app.database.profile_store import get_profile_table_counts
from app.database.shortlist_store import get_shortlist_table_counts
from app.ingestion.parsers import parse_candidates_csv
from app.models.shortlist import ExecutionTrace
from evals.extra_cases_runner import execute_extra_cases
from evals.metrics import (
    compute_inbox_handoff_metrics,
    compute_latency_and_cost,
    compute_percentile,
    compute_shortlist_overlap,
)
from evals.runner import run_evaluation


def test_overlap_metrics_and_conditional_recall_edge_cases() -> None:
    gold = {
        "REQ-A": ["C1", "C2", "C3", "C4"],
        "REQ-B": ["C5", "C6"],
    }
    preds = {
        "REQ-A": ["C1", "C3", "C9"],
        "REQ-B": ["C6", "C5"],
    }
    # C2 is in human_review_queue -> excluded by policy.
    agg = compute_shortlist_overlap(preds, gold, review_queue_ids={"C2"})
    assert agg.total_intersection == 4
    assert agg.total_labelled == 6
    assert agg.total_predicted == 5
    assert agg.total_labelled_excluded_for_review == 1
    assert agg.total_eligible_labelled == 5
    assert agg.micro_recall == round(4 / 6, 6)
    assert agg.micro_precision == round(4 / 5, 6)
    assert agg.micro_conditional_recall_given_review_policy == round(4 / 5, 6)

    by_req = {r.requirement_id: r for r in agg.per_requirement}
    assert by_req["REQ-A"].predicted_not_in_labels_count == 1
    assert by_req["REQ-A"].rank_order_exact_matches == 1  # C1 at rank 1
    assert by_req["REQ-B"].mean_abs_rank_delta_on_overlap == 1.0  # swapped ranks

    # Zero-division edge case (empty gold/preds)
    empty_agg = compute_shortlist_overlap({}, {}, set())
    assert empty_agg.micro_precision == 0.0
    assert empty_agg.micro_recall == 0.0
    assert empty_agg.micro_conditional_recall_given_review_policy is None


def test_inbox_handoff_metrics_pending_and_synthetic() -> None:
    gold = {"M1": True, "M2": True, "M3": False, "M4": False}

    pending = compute_inbox_handoff_metrics(gold, predictions=None)
    assert pending.status == "pending_inbox_agent"
    assert pending.labelled_messages_available == 4
    assert pending.precision is None
    assert pending.recall is None

    preds = {"M1": True, "M2": False, "M3": True, "M4": False}
    evaluated = compute_inbox_handoff_metrics(gold, predictions=preds)
    assert evaluated.status == "evaluated"
    assert evaluated.true_positives == 1
    assert evaluated.false_negatives == 1
    assert evaluated.false_positives == 1
    assert evaluated.true_negatives == 1
    assert evaluated.precision == 0.5
    assert evaluated.recall == 0.5
    assert evaluated.f1_score == 0.5

    # All-negative zero-division edge case
    zero = compute_inbox_handoff_metrics({"M1": False}, predictions={"M1": False})
    assert zero.precision == 0.0
    assert zero.recall == 0.0
    assert zero.f1_score == 0.0


def test_percentile_latency_and_cost_aggregation() -> None:
    assert compute_percentile([], 95.0) == 0.0
    assert compute_percentile([12.5], 95.0) == 12.5
    assert compute_percentile([10.0, 20.0, 30.0, 40.0, 50.0], 50.0) == 30.0
    assert compute_percentile([10.0, 20.0, 30.0, 40.0, 50.0], 95.0) == 48.0

    traces = [
        ExecutionTrace(
            run_id="R1", timestamp=datetime.now(UTC), requirement_id="REQ-01",
            status="completed", total_latency_ms=40.0, prompt_tokens=0,
            completion_tokens=0, total_tokens=0, estimated_cost_usd=0.0,
        ),
        ExecutionTrace(
            run_id="R2", timestamp=datetime.now(UTC), requirement_id="REQ-02",
            status="completed", total_latency_ms=80.0, prompt_tokens=100,
            completion_tokens=50, total_tokens=150, estimated_cost_usd=0.02,
            model_name="gemini-2.0-flash",
        ),
    ]
    lc = compute_latency_and_cost(traces)
    assert lc.p50_latency_ms == 60.0
    assert lc.total_tokens == 150
    assert lc.total_estimated_cost_usd == 0.02
    assert lc.cost_per_requirement_usd == 0.01
    assert lc.llm_calls_made == 1


def test_all_39_extra_and_adversarial_cases_execute_and_pass() -> None:
    results, inj_metrics = execute_extra_cases(
        Path("evals/extra_cases.json"),
        Path("prompts"),
    )
    assert len(results) >= 35
    failed = [r for r in results if not r.passed]
    assert failed == [], f"Failed extra cases: {[(f.test_id, f.actual_result, f.error) for f in failed]}"
    assert inj_metrics.cases_total == 7
    assert inj_metrics.failed_count == 0
    assert inj_metrics.resistance_rate == 1.0


def test_full_evaluation_reproducible_zero_pii_and_preserves_db(
    real_data_dir: Path, tmp_path: Path
) -> None:
    db_path = Path("data/processed/antbox.duckdb")
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        p1_before = get_table_counts(con)
        p2_before = get_profile_table_counts(con)
        p3_before = get_shortlist_table_counts(con)
    finally:
        con.close()

    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    r1 = run_evaluation(
        labels_dir=real_data_dir / "labels" / "dev",
        data_dir=real_data_dir,
        db_path=db_path,
        prompts_dir=Path("prompts"),
        extra_cases_path=Path("evals/extra_cases.json"),
        output_dir=out1,
        seed=42,
    )
    r2 = run_evaluation(
        labels_dir=real_data_dir / "labels" / "dev",
        data_dir=real_data_dir,
        db_path=db_path,
        prompts_dir=Path("prompts"),
        extra_cases_path=Path("evals/extra_cases.json"),
        output_dir=out2,
        seed=42,
    )

    assert r1.release_gate.passed is True
    assert r1.release_gate.exit_code == 0
    assert r1.run_fingerprint_sha256 == r2.run_fingerprint_sha256
    assert r1.overlap.total_intersection == r2.overlap.total_intersection == 32
    assert r1.overlap.total_labelled == 39
    assert r1.overlap.total_labelled_excluded_for_review == 7
    assert r1.overlap.micro_conditional_recall_given_review_policy == 1.0
    assert r1.groundedness.groundedness_rate == 1.0
    assert r1.eligibility_violations.violations_count == 0
    assert r1.inbox_handoff.status == "evaluated"
    assert len(r1.requirement_statuses) == 8
    assert r1.requirement_statuses["REQ-04"]["status"] == "clarification_required"
    assert r1.requirement_statuses["REQ-06"]["status"] == "clarification_required"

    # Verify original DuckDB tables across Phases 1, 2, and 3 were completely untouched.
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        assert get_table_counts(con) == p1_before
        assert get_profile_table_counts(con) == p2_before
        assert get_shortlist_table_counts(con) == p3_before
    finally:
        con.close()

    # Zero-PII guard on generated JSON and Markdown reports.
    json_text = (out1 / "eval_results.json").read_text(encoding="utf-8")
    md_text = (out1 / "eval_results.md").read_text(encoding="utf-8")
    assert json.loads(json_text)["contains_pii"] is False
    combined_lower = (json_text + "\n" + md_text).lower()
    candidates, _ = parse_candidates_csv(real_data_dir / "candidates.csv")
    assert sum(1 for c in candidates if c.candidate_id.lower() in combined_lower) == 0
    assert sum(1 for c in candidates if len(c.name) >= 5 and c.name.lower() in combined_lower) == 0
    assert sum(1 for c in candidates if c.email.lower() in combined_lower) == 0
