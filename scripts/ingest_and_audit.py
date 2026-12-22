"""CLI entrypoint for Phase 1 deterministic ingestion and zero-PII data auditing."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.config import Settings, resolve_data_dir
from app.ingestion.pipeline import run_phase1_pipeline


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="AntBox Phase 1: deterministic dataset ingestion and aggregate audit.",
    )
    parser.add_argument("--data-dir", type=Path, default=None, help="Path to data pack directory.")
    parser.add_argument("--db-path", type=Path, default=None, help="Path to DuckDB database file.")
    parser.add_argument(
        "--reports-dir", type=Path, default=None, help="Output directory for audit reports."
    )
    parser.add_argument(
        "--audit-only",
        action="store_true",
        help="Generate audit reports without writing to DuckDB.",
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

    report, table_counts = run_phase1_pipeline(
        data_dir=data_dir,
        db_path=db_path,
        reports_dir=reports_dir,
        audit_only=args.audit_only,
    )

    print(f"Overall status : {report.summary['overall_status']}")
    print(f"Fingerprint    : {report.dataset_fingerprint_sha256}")
    print(
        f"Checks         : {report.summary['passed_checks']} passed, "
        f"{report.summary['warning_checks']} warning(s), "
        f"{report.summary['failed_checks']} failure(s)"
    )
    print(f"Dataset counts : {report.dataset_counts}")
    if table_counts is not None:
        print(f"DuckDB path    : {db_path}")
        print(f"DuckDB rows    : {table_counts}")
    print(f"Reports dir    : {reports_dir}")

    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
