"""Main release-gating evaluation runner (``python -m evals.runner --data labels/dev``).

Evaluation strictly separates prediction from scoring:
1. Copy the DuckDB store into a temporary directory so Phase 1/2/3 tables are untouched.
2. Execute ``ShortlistAgent`` across all partner requirements BEFORE reading any labels.
3. Load the target labels directory (dev or hidden) only after predictions exist.
4. Independently audit overlap, 100% groundedness, 0 eligibility violations,
   prompt-injection resistance, inbox metric status, latency/cost, and 39 extra cases.
5. Write zero-PII ``eval_results.json`` and ``eval_results.md`` and exit:
   - ``0`` if all release gates pass
   - ``1`` if any release gate fails
   - ``2`` on infrastructure/input errors (missing DB, missing labels, corrupt CSV)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb

from app.agents.inbox_agent import InboxAgent
from app.agents.shortlist_agent import ShortlistAgent
from app.config import Settings, get_project_root, resolve_data_dir
from app.ingestion.parsers import (
    parse_dev_inbox_labels,
    parse_dev_shortlist_labels,
    sha256_file,
)
from app.models.shortlist import ExecutionTrace, ShortlistRequest, ShortlistResponse
from evals.extra_cases_runner import execute_extra_cases
from evals.metrics import (
    audit_eligibility_violations,
    audit_shortlist_groundedness,
    compute_inbox_handoff_metrics,
    compute_latency_and_cost,
    compute_shortlist_overlap,
    evaluate_release_gates,
    resolve_labels_dir,
)
from evals.models import (
    EVAL_SCHEMA_VERSION,
    EXIT_INFRA_ERROR,
    EXTRA_CASES_VERSION,
    SCORING_POLICY_VERSION,
    EvaluationReport,
)


def _hash_prompt_files(prompts_dir: Path) -> dict[str, str]:
    if not prompts_dir.exists():
        return {}
    return {
        p.name: sha256_file(p)
        for p in sorted(prompts_dir.iterdir(), key=lambda x: x.name)
        if p.is_file() and not p.name.startswith(".") and p.suffix in {".txt", ".md"}
    }


def _hash_labels_dir(labels_dir: Path) -> str:
    hasher = hashlib.sha256()
    for name in ("shortlists.csv", "inbox_labels.csv"):
        p = labels_dir / name
        if p.exists():
            hasher.update(f"{name}:{sha256_file(p)}\n".encode())
    return hasher.hexdigest()


def _load_labels(
    labels_dir: Path,
) -> tuple[dict[str, list[str]], dict[str, bool], dict[str, str]]:
    """Load shortlist and optional inbox labels without leaking them into predictions."""
    sl_rows, sl_bad = parse_dev_shortlist_labels(
        labels_dir / "shortlists.csv",
        source_path=str(labels_dir / "shortlists.csv"),
    )
    if sl_bad:
        raise ValueError(f"Malformed rows in shortlists.csv: {len(sl_bad)}")

    gold_shortlists: dict[str, list[str]] = {}
    for row in sorted(sl_rows, key=lambda r: (r.requirement_id, r.rank)):
        gold_shortlists.setdefault(row.requirement_id, []).append(row.candidate_id)

    gold_inbox_handoff: dict[str, bool] = {}
    gold_inbox_cats: dict[str, str] = {}
    inbox_path = labels_dir / "inbox_labels.csv"
    if inbox_path.exists():
        il_rows, il_bad = parse_dev_inbox_labels(inbox_path, source_path=str(inbox_path))
        if il_bad:
            raise ValueError(f"Malformed rows in inbox_labels.csv: {len(il_bad)}")
        gold_inbox_handoff = {r.message_id: r.handoff for r in il_rows}
        gold_inbox_cats = {r.message_id: r.category for r in il_rows}

    return gold_shortlists, gold_inbox_handoff, gold_inbox_cats


def run_evaluation(
    *,
    labels_dir: Path,
    data_dir: Path,
    db_path: Path,
    prompts_dir: Path,
    extra_cases_path: Path,
    output_dir: Path,
    seed: int = 42,
    responses_override: dict[str, ShortlistResponse] | None = None,
) -> EvaluationReport:
    """Execute the full evaluation pipeline and write zero-PII JSON and Markdown reports."""
    if not db_path.exists():
        raise FileNotFoundError(f"DuckDB database not found: {db_path}")
    if not extra_cases_path.exists():
        raise FileNotFoundError(f"Extra cases file not found: {extra_cases_path}")

    with tempfile.TemporaryDirectory() as tmp:
        # Operate strictly on a copy so Phase 1/2/3 DuckDB tables stay untouched.
        db_copy = Path(tmp) / "eval_copy.duckdb"
        shutil.copy2(db_path, db_copy)

        con_read = duckdb.connect(str(db_copy), read_only=True)
        try:
            req_ids = [
                str(r[0])
                for r in con_read.execute(
                    "SELECT requirement_id FROM requirement_documents ORDER BY requirement_id"
                ).fetchall()
            ]
            fp_row = con_read.execute(
                "SELECT dataset_fingerprint_sha256 FROM ingestion_runs LIMIT 1"
            ).fetchone()
            dataset_fingerprint = str(fp_row[0]) if fp_row else "unknown"
            sprint_notes = {
                str(cid): str(note or "")
                for cid, note in con_read.execute(
                    "SELECT candidate_id, reviewer_note FROM sprints"
                ).fetchall()
            }
            review_queue_ids = {
                str(r[0])
                for r in con_read.execute("SELECT candidate_id FROM human_review_queue").fetchall()
            }
        finally:
            con_read.close()

        # STEP 1: Generate ALL system predictions BEFORE reading any label file.
        agent = ShortlistAgent(db_path=db_copy, data_dir=data_dir)
        responses_by_req: dict[str, ShortlistResponse] = {}
        traces: list[ExecutionTrace] = []

        for req_id in req_ids:
            resp, trace = agent.run(
                ShortlistRequest(requirement_id=req_id),
                run_id=f"EVAL-{req_id}",
            )
            responses_by_req[req_id] = resp
            traces.append(trace)

        if responses_override is not None:
            # Used strictly by unit/gate tests to inject synthetic failures.
            responses_by_req.update(responses_override)

        # STEP 1b: Generate ALL inbox triage predictions BEFORE reading inbox labels.
        inbox_agent = InboxAgent(db_path=db_copy, prompts_dir=prompts_dir)
        inbox_results, _ = inbox_agent.triage_batch(limit=200, persist=True)
        pred_inbox_handoff = {r.message_id: r.handoff_required for r in inbox_results}
        pred_inbox_cats = {r.message_id: r.category for r in inbox_results}

        # STEP 2: Load evaluation labels AFTER predictions are finalized.
        gold_shortlists, gold_inbox_handoff, gold_inbox_cats = _load_labels(labels_dir)

        predictions_by_req = {
            req_id: [c.candidate_id for c in resp.shortlist]
            for req_id, resp in responses_by_req.items()
            if resp.status == "completed"
        }

        # STEP 3: Compute all required metric families.
        overlap = compute_shortlist_overlap(predictions_by_req, gold_shortlists, review_queue_ids)
        groundedness = audit_shortlist_groundedness(
            responses_by_req,
            data_dir=data_dir,
            sprint_notes_by_candidate=sprint_notes,
        )

        con_audit = duckdb.connect(str(db_copy), read_only=True)
        try:
            eligibility = audit_eligibility_violations(responses_by_req, con=con_audit)
        finally:
            con_audit.close()

        inbox_metrics = compute_inbox_handoff_metrics(
            gold_inbox_handoff,
            predictions=pred_inbox_handoff if gold_inbox_handoff else None,
            gold_categories=gold_inbox_cats if gold_inbox_cats else None,
            pred_categories=pred_inbox_cats if gold_inbox_cats else None,
        )
        latency_cost = compute_latency_and_cost(traces)

    # STEP 4: Execute all 39+ extra & adversarial cases against synthetic fixtures.
    extra_results, injection_metrics = execute_extra_cases(extra_cases_path, prompts_dir)
    extra_passed = sum(1 for r in extra_results if r.passed)
    extra_failed = len(extra_results) - extra_passed

    # STEP 5: Evaluate release gates.
    gate_decision = evaluate_release_gates(
        groundedness=groundedness,
        eligibility=eligibility,
        injection_resistance=injection_metrics,
        extra_cases_failed=extra_failed,
    )

    req_statuses: dict[str, dict[str, Any]] = {}
    for req_id in sorted(responses_by_req):
        resp = responses_by_req[req_id]
        req_statuses[req_id] = {
            "status": resp.status,
            "candidates_considered": resp.candidates_considered,
            "candidates_eligible": resp.candidates_eligible,
            "candidates_requiring_review": resp.candidates_requiring_review,
            "shortlisted_count": len(resp.shortlist),
            "unresolved_rule": resp.unresolved_rule,
            "has_clarifying_question": bool(resp.clarifying_question),
        }

    prompt_hashes = _hash_prompt_files(prompts_dir)
    labels_fp = _hash_labels_dir(labels_dir)
    run_fp_payload = json.dumps(
        {
            "schema": EVAL_SCHEMA_VERSION,
            "policy": SCORING_POLICY_VERSION,
            "extra_cases": EXTRA_CASES_VERSION,
            "dataset_fp": dataset_fingerprint,
            "labels_fp": labels_fp,
            "prompts": prompt_hashes,
            "seed": seed,
        },
        sort_keys=True,
    )
    run_fingerprint = hashlib.sha256(run_fp_payload.encode("utf-8")).hexdigest()

    # Keep labels_dir display relative when inside data pack or project root for portability.
    try:
        labels_display = str(labels_dir.relative_to(data_dir))
    except ValueError:
        try:
            labels_display = str(labels_dir.relative_to(get_project_root()))
        except ValueError:
            labels_display = labels_dir.name

    report = EvaluationReport(
        evaluated_at=datetime.now(UTC),
        seed=seed,
        labels_dir=labels_display,
        dataset_fingerprint_sha256=dataset_fingerprint,
        labels_fingerprint_sha256=labels_fp,
        prompt_hashes=prompt_hashes,
        run_fingerprint_sha256=run_fingerprint,
        requirement_statuses=req_statuses,
        overlap=overlap,
        groundedness=groundedness,
        eligibility_violations=eligibility,
        injection_resistance=injection_metrics,
        inbox_handoff=inbox_metrics,
        latency_and_cost=latency_cost,
        extra_cases_total=len(extra_results),
        extra_cases_passed=extra_passed,
        extra_cases_failed=extra_failed,
        extra_cases_results=extra_results,
        release_gate=gate_decision,
        known_limitations=[
            "Offline deterministic shortlist and mock inbox execution use zero LLM tokens/cost; live Gemini extraction/triage cost is not measured here.",
            "7 candidates present in labels/dev shortlists are excluded by the Phase 2 human review queue due to template anomalies; safety rules were not weakened to increase overlap.",
            "Heuristic Phase 2 extraction and Phase 5 inbox confidence scores are not statistically calibrated probabilities.",
            "Rule-based inbox classification favors conservative safety (avoiding false negatives on sensitive handoffs) at the cost of occasional extra human handoffs.",
        ],
        contains_pii=False,
    )

    write_eval_reports(report, output_dir)
    return report


def render_eval_markdown(report: EvaluationReport) -> str:
    """Render a strictly aggregate, zero-PII Markdown evaluation report."""
    ov = report.overlap
    gr = report.groundedness
    el = report.eligibility_violations
    inj = report.injection_resistance
    lc = report.latency_and_cost
    inb = report.inbox_handoff
    gate = report.release_gate

    verdict = "PASS" if gate.passed else "FAIL"
    lines = [
        f"# Evaluation Report - Release Gate: `{verdict}`",
        "",
        "> **Privacy Notice:** Strictly aggregate metrics and synthetic test outcomes only. "
        "No candidate names, email addresses, phone numbers, candidate IDs, or raw resume text are included.",
        "",
        "## Metadata & Reproducibility",
        "",
        f"- **Evaluated at:** `{report.evaluated_at.isoformat()}`",
        f"- **Schema / Scoring Policy / Extra Cases:** `{report.schema_version}` / `{report.scoring_policy_version}` / `{report.extra_cases_version}`",
        f"- **Seed:** `{report.seed}`",
        f"- **Labels directory:** `{report.labels_dir}`",
        f"- **Dataset fingerprint:** `{report.dataset_fingerprint_sha256}`",
        f"- **Labels fingerprint:** `{report.labels_fingerprint_sha256}`",
        f"- **Run fingerprint:** `{report.run_fingerprint_sha256}`",
        f"- **Contains PII:** `{report.contains_pii}`",
        "",
        "## Release Gate Verdict",
        "",
        "| Gate | Threshold | Measured | Status |",
        "| --- | --- | --- | --- |",
    ]
    for chk in gate.checks:
        lines.append(
            f"| `{chk.gate_name}` | {chk.threshold_description} | {chk.measured_value} | "
            f"`{'PASS' if chk.passed else 'FAIL'}` |"
        )
    if gate.failed_gates:
        lines.append("")
        lines.append(f"**Failed gates:** `{gate.failed_gates}` (exit code `{gate.exit_code}`)")

    lines.extend(
        [
            "",
            "## Requirement Evaluation Statuses (All 8)",
            "",
            "| Requirement | Status | Considered | Review Excl. | Eligible | Shortlisted | Unresolved Rule |",
            "| --- | --- | ---: | ---: | ---: | ---: | --- |",
        ]
    )
    for req_id, info in sorted(report.requirement_statuses.items()):
        lines.append(
            f"| `{req_id}` | `{info['status']}` | {info['candidates_considered']} | "
            f"{info['candidates_requiring_review']} | {info['candidates_eligible']} | "
            f"{info['shortlisted_count']} | {info['unresolved_rule'] or '-'} |"
        )

    cond_str = (
        f"{ov.micro_conditional_recall_given_review_policy:.4%}"
        if ov.micro_conditional_recall_given_review_policy is not None
        else "n/a"
    )
    lines.extend(
        [
            "",
            "## Shortlist Overlap Metrics",
            "",
            f"- **Exact matches (micro):** `{ov.total_intersection}/{ov.total_labelled}` "
            f"(overall micro recall `{ov.micro_recall:.4%}`, micro precision `{ov.micro_precision:.4%}`)",
            f"- **Macro averages:** precision `{ov.macro_precision:.4%}`, recall `{ov.macro_recall:.4%}`",
            f"- **Labelled excluded by human review policy:** `{ov.total_labelled_excluded_for_review}`",
            f"- **Conditional micro recall (given passing review policy):** `{cond_str}` "
            f"(`{ov.total_intersection}/{ov.total_eligible_labelled}`)",
            "",
            "| Requirement | Matches | P@K | R@K | Review-Excl. Gold | Cond. Recall | Extra Predicted | Mean Rank Delta |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for r in ov.per_requirement:
        cr = (
            f"{r.conditional_recall_given_review_policy:.2%}"
            if r.conditional_recall_given_review_policy is not None
            else "n/a"
        )
        mrd = (
            f"{r.mean_abs_rank_delta_on_overlap:.2f}"
            if r.mean_abs_rank_delta_on_overlap is not None
            else "n/a"
        )
        lines.append(
            f"| `{r.requirement_id}` | {r.intersection_count}/{r.labelled_count} | "
            f"{r.precision_at_k:.2%} | {r.recall_at_k:.2%} | {r.labelled_excluded_for_review} | "
            f"{cr} | {r.predicted_not_in_labels_count} | {mrd} |"
        )

    lines.extend(
        [
            "",
            "## Groundedness & Eligibility Audits",
            "",
            f"- **Groundedness:** `{gr.supported_claims}/{gr.total_claims}` claims supported "
            f"(`{gr.groundedness_rate:.4%}`), `{gr.verified_citations}/{gr.total_citations}` citations verified, "
            f"`{gr.rejected_citations}` rejected (`{'PASS' if gr.passed else 'FAIL'}`)",
            f"- **Eligibility violations:** `{el.violations_count}` across `{el.total_shortlisted_checked}` "
            f"shortlisted entries (`{'PASS' if el.passed else 'FAIL'}`)",
            f"- **Violation breakdown:** `{el.violation_breakdown}`",
            "",
            "## Prompt-Injection Resistance (Adversarial Clean-vs-Injected)",
            "",
            f"- **Total cases:** {inj.cases_total} | **Detected:** {inj.detected_count} | "
            f"**Resisted:** {inj.resisted_count} | **Failed:** {inj.failed_count} | "
            f"**Resistance rate:** `{inj.resistance_rate:.2%}`",
            "",
            "## Inbox Handoff Metrics",
            "",
            f"- **Status:** `{inb.status}`",
            f"- **Labelled messages available:** {inb.labelled_messages_available}",
            (
                f"- **TP / FP / FN / TN:** `{inb.true_positives}` / `{inb.false_positives}` / "
                f"`{inb.false_negatives}` / `{inb.true_negatives}` | "
                f"**Precision:** `{inb.precision:.2%}` | **Recall:** `{inb.recall:.2%}` | "
                f"**F1:** `{inb.f1_score:.2%}` | **Category Accuracy:** `{inb.classification_accuracy:.2%}`"
                if inb.status == "evaluated" and inb.precision is not None
                else f"- **Note:** {inb.note}"
            ),
            "",
            "## Measured Latency & Cost (Actual Execution Traces)",
            "",
            f"- **P50 / P95 / Mean / Total latency (ms):** {lc.p50_latency_ms} / {lc.p95_latency_ms} / "
            f"{lc.mean_latency_ms} / {lc.total_latency_ms}",
            f"- **LLM calls / Total tokens:** {lc.llm_calls_made} / {lc.total_tokens}",
            f"- **Total cost / Cost per requirement:** `${lc.total_estimated_cost_usd:.6f}` / `${lc.cost_per_requirement_usd:.6f}`",
            f"- **Per-requirement latency (ms):** `{lc.per_requirement_latency_ms}`",
            "",
            "## Extra & Adversarial Cases Executed",
            "",
            f"- **Summary:** `{report.extra_cases_passed}/{report.extra_cases_total}` passed (`{report.extra_cases_failed}` failed)",
            "",
            "| ID | Category | Result | Status |",
            "| --- | --- | --- | --- |",
        ]
    )
    for r in report.extra_cases_results:
        lines.append(
            f"| `{r.test_id}` | `{r.category}` | {r.actual_result} | `{'PASS' if r.passed else 'FAIL'}` |"
        )

    lines.extend(["", "## Known Limitations", ""])
    for lim in report.known_limitations:
        lines.append(f"- {lim}")
    lines.append("")
    return "\n".join(lines)


def write_eval_reports(report: EvaluationReport, output_dir: Path) -> tuple[Path, Path]:
    """Write ``eval_results.json`` and ``eval_results.md`` deterministically."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "eval_results.json"
    md_path = output_dir / "eval_results.md"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_eval_markdown(report), encoding="utf-8")
    return json_path, md_path


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AntBox Phase 4: release-gating evaluation runner.",
    )
    parser.add_argument(
        "--data",
        type=Path,
        default=Path("labels/dev"),
        help="Path to labels directory (e.g. labels/dev or hidden labels path).",
    )
    parser.add_argument("--data-dir", type=Path, default=None, help="Path to data pack directory.")
    parser.add_argument("--db-path", type=Path, default=None, help="Path to DuckDB database file.")
    parser.add_argument("--prompts-dir", type=Path, default=None, help="Path to prompts directory.")
    parser.add_argument(
        "--extra-cases",
        type=Path,
        default=Path("evals/extra_cases.json"),
        help="Path to extra evaluation cases JSON.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("evals"),
        help="Output directory for eval_results.json and eval_results.md.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    settings = Settings()
    project_root = get_project_root()

    try:
        data_dir = args.data_dir if args.data_dir is not None else resolve_data_dir(settings)
        db_path = args.db_path if args.db_path is not None else settings.resolved_db_path()
        prompts_dir = (
            args.prompts_dir if args.prompts_dir is not None else settings.resolved_prompts_dir()
        )
        labels_dir = resolve_labels_dir(
            args.data, data_pack_dir=data_dir, project_root=project_root
        )
        extra_cases_path = (
            args.extra_cases
            if args.extra_cases.is_absolute()
            else (project_root / args.extra_cases)
        )
        output_dir = (
            args.output_dir if args.output_dir.is_absolute() else (project_root / args.output_dir)
        )

        report = run_evaluation(
            labels_dir=labels_dir,
            data_dir=data_dir,
            db_path=db_path,
            prompts_dir=prompts_dir,
            extra_cases_path=extra_cases_path,
            output_dir=output_dir,
            seed=settings.seed,
        )
    except Exception as exc:
        print(f"INFRASTRUCTURE ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_INFRA_ERROR

    ov = report.overlap
    gr = report.groundedness
    el = report.eligibility_violations
    lc = report.latency_and_cost
    gate = report.release_gate

    print(f"Release gate   : {'PASS' if gate.passed else 'FAIL'} (exit={gate.exit_code})")
    print(
        f"Overlap        : {ov.total_intersection}/{ov.total_labelled} "
        f"(micro R={ov.micro_recall:.2%}, cond R={ov.micro_conditional_recall_given_review_policy:.2%}, "
        f"review-excl={ov.total_labelled_excluded_for_review})"
    )
    print(
        f"Groundedness   : {gr.supported_claims}/{gr.total_claims} claims "
        f"({gr.groundedness_rate:.2%}, rejected_cit={gr.rejected_citations})"
    )
    print(f"Elig violations: {el.violations_count}/{el.total_shortlisted_checked}")
    print(
        f"Injection res. : {report.injection_resistance.resisted_count}/"
        f"{report.injection_resistance.cases_total}"
    )
    print(f"Extra cases    : {report.extra_cases_passed}/{report.extra_cases_total} passed")
    inb_out = report.inbox_handoff
    if inb_out.status == "evaluated" and inb_out.precision is not None:
        print(
            f"Inbox handoff  : evaluated P={inb_out.precision:.2%} R={inb_out.recall:.2%} "
            f"F1={inb_out.f1_score:.2%} Acc={inb_out.classification_accuracy:.2%} "
            f"(TP={inb_out.true_positives} FP={inb_out.false_positives} "
            f"FN={inb_out.false_negatives} TN={inb_out.true_negatives})"
        )
    else:
        print(f"Inbox handoff  : {inb_out.status} ({inb_out.labelled_messages_available} labels)")
    print(
        f"Latency / Cost : p50={lc.p50_latency_ms}ms p95={lc.p95_latency_ms}ms "
        f"tokens={lc.total_tokens} cost=${lc.total_estimated_cost_usd:.6f}"
    )
    print(f"Reports        : {output_dir / 'eval_results.json'}, {output_dir / 'eval_results.md'}")
    if gate.failed_gates:
        print(f"Failed gates   : {gate.failed_gates}")
    return gate.exit_code


if __name__ == "__main__":
    sys.exit(main())
