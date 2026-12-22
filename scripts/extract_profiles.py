"""CLI entrypoint for Phase 2 resume extraction and zero-PII aggregate reporting."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import Settings, resolve_data_dir
from app.extraction.pipeline import run_resume_extraction_pipeline


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AntBox Phase 2: extract typed, evidence-backed resume profiles.",
    )
    parser.add_argument("--data-dir", type=Path, default=None, help="Path to data pack directory.")
    parser.add_argument("--db-path", type=Path, default=None, help="Path to DuckDB database file.")
    parser.add_argument(
        "--reports-dir", type=Path, default=None, help="Output directory for extraction reports."
    )
    parser.add_argument(
        "--prompts-dir", type=Path, default=None, help="Directory holding versioned prompts."
    )
    parser.add_argument(
        "--no-db",
        action="store_true",
        help="Generate reports without writing Phase 2 tables to DuckDB.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    settings = Settings()

    data_dir = args.data_dir if args.data_dir is not None else resolve_data_dir(settings)
    db_path = args.db_path if args.db_path is not None else settings.resolved_db_path()
    reports_dir = (
        args.reports_dir if args.reports_dir is not None else settings.resolved_reports_dir()
    )
    prompts_dir = (
        args.prompts_dir if args.prompts_dir is not None else settings.resolved_prompts_dir()
    )

    _, report, table_counts = run_resume_extraction_pipeline(
        data_dir=data_dir,
        db_path=db_path,
        reports_dir=reports_dir,
        prompts_dir=prompts_dir,
        settings=settings,
        write_db=not args.no_db,
    )

    print(f"Provider/Model : {report.provider_name} / {report.model_name}")
    print(f"Prompt version : {report.prompt_version}")
    print(f"Status counts  : {report.status_breakdown}")
    print(
        f"Skills         : {report.totals['skills_extracted_total']} total "
        f"({report.totals['skills_demonstrated']} demonstrated, "
        f"{report.totals['skills_listed_only']} listed-only)"
    )
    print(
        f"Evidence check : {report.evidence_validation['spans_verified_exact_slice']}"
        f"/{report.evidence_validation['spans_total']} exact match "
        f"({report.evidence_validation['exact_slice_validation_rate']:.2%})"
    )
    print(f"Review queue   : {report.review_queue_summary['total_in_review_queue']} profile(s)")
    if table_counts is not None:
        print(f"DuckDB rows    : {table_counts}")
    print(f"Reports dir    : {reports_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
