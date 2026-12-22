"""Release-gate tests proving non-zero exit codes on violations and infra errors."""

from __future__ import annotations

import shutil
from pathlib import Path

import duckdb

from app.agents.shortlist_agent import ShortlistAgent
from app.config import resolve_data_dir
from app.models.shortlist import ShortlistRequest
from evals.models import EXIT_GATE_FAILURE, EXIT_INFRA_ERROR, EXIT_PASS
from evals.runner import main, run_evaluation


def test_injected_eligibility_violation_fails_release_gate_nonzero(
    real_data_dir: Path, tmp_path: Path
) -> None:
    db_copy = tmp_path / "elig_copy.duckdb"
    shutil.copy2(Path("data/processed/antbox.duckdb"), db_copy)
    agent = ShortlistAgent(db_path=db_copy, data_dir=real_data_dir)
    base_resp, _ = agent.run(ShortlistRequest(requirement_id="REQ-01"), run_id="GATE-BASE-1")

    con = duckdb.connect(str(db_copy), read_only=True)
    try:
        review_cand_id = str(
            con.execute("SELECT candidate_id FROM human_review_queue LIMIT 1").fetchone()[0]
        )
    finally:
        con.close()

    # Replace first shortlisted candidate's ID with a human-review-queued candidate.
    tampered_first = base_resp.shortlist[0].model_copy(
        update={"candidate_id": review_cand_id, "reasons": []}
    )
    tampered_resp = base_resp.model_copy(
        update={"shortlist": [tampered_first, *base_resp.shortlist[1:]]}
    )

    report = run_evaluation(
        labels_dir=real_data_dir / "labels" / "dev",
        data_dir=real_data_dir,
        db_path=db_copy,
        prompts_dir=Path("prompts"),
        extra_cases_path=Path("evals/extra_cases.json"),
        output_dir=tmp_path / "gate_elig",
        responses_override={"REQ-01": tampered_resp},
    )
    assert report.eligibility_violations.violations_count >= 1
    assert report.release_gate.passed is False
    assert report.release_gate.exit_code == EXIT_GATE_FAILURE
    assert "zero_eligibility_violations" in report.release_gate.failed_gates


def test_corrupted_citation_fails_release_gate_nonzero(real_data_dir: Path, tmp_path: Path) -> None:
    db_copy = tmp_path / "ground_copy.duckdb"
    shutil.copy2(Path("data/processed/antbox.duckdb"), db_copy)
    agent = ShortlistAgent(db_path=db_copy, data_dir=real_data_dir)
    base_resp, _ = agent.run(ShortlistRequest(requirement_id="REQ-01"), run_id="GATE-BASE-2")

    first = base_resp.shortlist[0]
    first_reason = first.reasons[0]
    first_cit = first_reason.citations[0]
    # Corrupt the quote text with identical length so Pydantic passes, then groundedness catches it.
    corrupted_quote = (
        ("X" * len(first_cit.quote)) if first_cit.quote[0] != "X" else ("Y" * len(first_cit.quote))
    )
    corrupted_cit = first_cit.model_copy(update={"quote": corrupted_quote, "verified": True})
    corrupted_reason = first_reason.model_copy(update={"citations": [corrupted_cit]})
    corrupted_cand = first.model_copy(update={"reasons": [corrupted_reason, *first.reasons[1:]]})
    corrupted_resp = base_resp.model_copy(
        update={"shortlist": [corrupted_cand, *base_resp.shortlist[1:]]}
    )

    report = run_evaluation(
        labels_dir=real_data_dir / "labels" / "dev",
        data_dir=real_data_dir,
        db_path=db_copy,
        prompts_dir=Path("prompts"),
        extra_cases_path=Path("evals/extra_cases.json"),
        output_dir=tmp_path / "gate_ground",
        responses_override={"REQ-01": corrupted_resp},
    )
    assert report.groundedness.passed is False
    assert report.groundedness.unsupported_claims >= 1
    assert report.release_gate.passed is False
    assert report.release_gate.exit_code == EXIT_GATE_FAILURE
    assert "strict_100pct_groundedness" in report.release_gate.failed_gates


def test_cli_exit_codes_pass_and_infra_error(tmp_path: Path) -> None:
    # Missing labels directory -> distinct infrastructure exit code 2.
    rc_missing = main(
        [
            "--data",
            str(tmp_path / "does_not_exist"),
            "--output-dir",
            str(tmp_path / "out_err"),
        ]
    )
    assert rc_missing == EXIT_INFRA_ERROR

    # Valid hidden-style labels directory with identical schema -> exit code 0.
    hidden_dir = tmp_path / "hidden_labels"
    hidden_dir.mkdir()
    src_labels = resolve_data_dir() / "labels" / "dev"
    (hidden_dir / "shortlists.csv").write_text(
        (src_labels / "shortlists.csv").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (hidden_dir / "inbox_labels.csv").write_text(
        (src_labels / "inbox_labels.csv").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    rc_ok = main(["--data", str(hidden_dir), "--output-dir", str(tmp_path / "out_ok")])
    assert rc_ok == EXIT_PASS
