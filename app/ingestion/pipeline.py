"""End-to-end Phase 1 deterministic ingestion and zero-PII audit pipeline."""

from __future__ import annotations

import json
from pathlib import Path

from app.database.duckdb_store import SCHEMA_VERSION, ingest_dataset_transactional
from app.ingestion.parsers import (
    load_raw_resumes,
    parse_candidates_csv,
    parse_dev_inbox_labels,
    parse_dev_shortlist_labels,
    parse_inbox_jsonl,
    parse_requirement_docs,
    parse_sprints_csv,
    sha256_bytes,
    sha256_file,
)
from app.ingestion.validators import (
    EXPECTED_REQUIREMENT_DOC_COUNT,
    build_resume_metadata_and_audit,
)
from app.models.records import (
    DataQualityAuditReport,
    IngestedDatasetBundle,
    MalformedRecord,
    SourceFileManifestRecord,
)

REQUIRED_INPUTS = (
    "candidates.csv",
    "sprints.csv",
    "inbox.jsonl",
    "resumes",
    "requirements",
    "labels/dev/shortlists.csv",
    "labels/dev/inbox_labels.csv",
)


def verify_required_inputs(data_dir: Path) -> None:
    """Fail fast listing every missing input file or directory."""
    missing = [rel for rel in REQUIRED_INPUTS if not (data_dir / rel).exists()]
    if missing:
        raise FileNotFoundError(
            f"Data pack at {data_dir} is missing required path(s): {', '.join(missing)}"
        )


def load_and_audit_dataset(
    data_dir: Path,
    *,
    expected_requirement_count: int = EXPECTED_REQUIREMENT_DOC_COUNT,
) -> tuple[IngestedDatasetBundle, DataQualityAuditReport]:
    """Read, validate, hash, and audit the local data pack without altering source files."""
    verify_required_inputs(data_dir)

    candidates_path = data_dir / "candidates.csv"
    sprints_path = data_dir / "sprints.csv"
    inbox_path = data_dir / "inbox.jsonl"
    resumes_dir = data_dir / "resumes"
    requirements_dir = data_dir / "requirements"
    shortlist_labels_path = data_dir / "labels/dev/shortlists.csv"
    inbox_labels_path = data_dir / "labels/dev/inbox_labels.csv"

    candidates, m_cand = parse_candidates_csv(candidates_path)
    sprints, m_sprints = parse_sprints_csv(sprints_path)
    inbox_messages, m_inbox = parse_inbox_jsonl(inbox_path)
    requirement_docs, m_reqs = parse_requirement_docs(requirements_dir)
    raw_resumes, unexpected_resume_files = load_raw_resumes(resumes_dir)
    dev_shortlist_labels, m_sl = parse_dev_shortlist_labels(shortlist_labels_path)
    dev_inbox_labels, m_il = parse_dev_inbox_labels(inbox_labels_path)

    malformed_records: list[MalformedRecord] = [
        *m_cand,
        *m_sprints,
        *m_inbox,
        *m_reqs,
        *m_sl,
        *m_il,
    ]

    # Build SHA-256 manifest across all source files
    manifest: list[SourceFileManifestRecord] = [
        SourceFileManifestRecord(
            relative_path="candidates.csv",
            dataset_name="candidates",
            byte_size=candidates_path.stat().st_size,
            sha256=sha256_file(candidates_path),
            record_count=len(candidates),
        ),
        SourceFileManifestRecord(
            relative_path="sprints.csv",
            dataset_name="sprints",
            byte_size=sprints_path.stat().st_size,
            sha256=sha256_file(sprints_path),
            record_count=len(sprints),
        ),
        SourceFileManifestRecord(
            relative_path="inbox.jsonl",
            dataset_name="inbox_messages",
            byte_size=inbox_path.stat().st_size,
            sha256=sha256_file(inbox_path),
            record_count=len(inbox_messages),
        ),
        SourceFileManifestRecord(
            relative_path="labels/dev/shortlists.csv",
            dataset_name="dev_shortlist_labels",
            byte_size=shortlist_labels_path.stat().st_size,
            sha256=sha256_file(shortlist_labels_path),
            record_count=len(dev_shortlist_labels),
        ),
        SourceFileManifestRecord(
            relative_path="labels/dev/inbox_labels.csv",
            dataset_name="dev_inbox_labels",
            byte_size=inbox_labels_path.stat().st_size,
            sha256=sha256_file(inbox_labels_path),
            record_count=len(dev_inbox_labels),
        ),
    ]

    for doc in requirement_docs:
        manifest.append(
            SourceFileManifestRecord(
                relative_path=doc.relative_path,
                dataset_name="requirement_documents",
                byte_size=doc.byte_size,
                sha256=doc.sha256,
                record_count=1,
            )
        )

    for cid in sorted(raw_resumes):
        path, raw_bytes = raw_resumes[cid]
        manifest.append(
            SourceFileManifestRecord(
                relative_path=f"resumes/{path.name}",
                dataset_name="resumes",
                byte_size=len(raw_bytes),
                sha256=sha256_bytes(raw_bytes),
                record_count=1,
            )
        )

    resume_metadata, report = build_resume_metadata_and_audit(
        schema_version=SCHEMA_VERSION,
        candidates=candidates,
        sprints=sprints,
        inbox_messages=inbox_messages,
        requirement_docs=requirement_docs,
        raw_resumes=raw_resumes,
        unexpected_resume_files=unexpected_resume_files,
        dev_shortlist_labels=dev_shortlist_labels,
        dev_inbox_labels=dev_inbox_labels,
        source_manifest=manifest,
        malformed_records=malformed_records,
        expected_requirement_count=expected_requirement_count,
    )

    bundle = IngestedDatasetBundle(
        schema_version=SCHEMA_VERSION,
        dataset_fingerprint_sha256=report.dataset_fingerprint_sha256,
        candidates=candidates,
        sprints=sprints,
        inbox_messages=inbox_messages,
        requirement_docs=requirement_docs,
        resume_metadata=resume_metadata,
        dev_shortlist_labels=dev_shortlist_labels,
        dev_inbox_labels=dev_inbox_labels,
        source_manifest=manifest,
        malformed_records=malformed_records,
    )
    return bundle, report


def render_audit_markdown(report: DataQualityAuditReport) -> str:
    """Render a strictly aggregate, zero-PII Markdown audit report."""
    lines: list[str] = [
        "# Data Quality Audit Report (Phase 1)",
        "",
        "> **Privacy Notice:** This report contains strictly aggregate counts and structural "
        "metrics. No candidate names, email addresses, phone numbers, URLs, candidate IDs, "
        "or raw text are included.",
        "",
        "## Summary",
        "",
        f"- **Overall status:** `{report.summary['overall_status']}`",
        f"- **Schema version:** `{report.schema_version}`",
        f"- **Dataset fingerprint (SHA-256):** `{report.dataset_fingerprint_sha256}`",
        f"- **Checks:** {report.summary['passed_checks']} passed, "
        f"{report.summary['warning_checks']} warning(s), "
        f"{report.summary['failed_checks']} failure(s) "
        f"(total: {report.summary['total_checks']})",
        f"- **Source files hashed:** {report.source_manifest_summary['total_files']} "
        f"({report.source_manifest_summary['total_bytes']:,} bytes)",
        f"- **Contains PII:** `{report.summary['contains_pii']}`",
        "",
        "## Dataset Counts",
        "",
        "| Dataset | Count |",
        "| --- | ---: |",
    ]
    for name, count in report.dataset_counts.items():
        lines.append(f"| `{name}` | {count} |")

    lines.extend(
        [
            "",
            "## Integrity & Quality Checks",
            "",
            "| Check ID | Category | Status | Count | Finding |",
            "| --- | --- | --- | ---: | --- |",
        ]
    )
    for check in report.integrity_checks:
        lines.append(
            f"| `{check.check_id}` | {check.category} | `{check.status.upper()}` "
            f"| {check.count} | {check.message} |"
        )

    res = report.anomalies["resumes"]
    cand = report.anomalies["candidates_form"]
    spr = report.anomalies["sprints"]
    inb = report.anomalies["inbox"]
    cgpa_stats = res["cgpa_abs_diff_stats"]

    lines.extend(
        [
            "",
            "## Anomaly Breakdown (Aggregate Only)",
            "",
            "### Resumes",
            "",
            "| Metric | Value |",
            "| --- | ---: |",
            f"| Empty resumes (0 stripped chars) | {res['empty_count']} |",
            f"| Nearly-empty resumes (< 100 stripped chars) | {res['nearly_empty_count']} |",
            f"| Missing standard section headers | {res['missing_standard_sections_count']} |",
            f"| Invalid UTF-8 encoding | {res['invalid_utf8_count']} |",
            f"| Missing email on resume | {res['missing_email_count']} |",
            f"| Resume/form email mismatches | {res['email_mismatch_with_form_count']} |",
            f"| Distinct emails shared across resumes | {res['shared_resume_emails_distinct']} |",
            f"| Candidates sharing a resume email | {res['candidates_sharing_resume_email_count']} |",
            f"| Missing CGPA on resume | {res['missing_cgpa_count']} |",
            f"| Resume/form CGPA mismatches | {res['cgpa_mismatch_with_form_count']} |",
            f"| - Resume CGPA higher than form | {res['cgpa_resume_higher_than_form_count']} |",
            f"| - Resume CGPA lower than form | {res['cgpa_resume_lower_than_form_count']} |",
            f"| - Abs CGPA delta (min / mean / max) | {cgpa_stats['min']} / {cgpa_stats['mean']} / {cgpa_stats['max']} |",
            f"| Resumes with malformed link(s) | {res['malformed_link_resumes_count']} |",
            f"| Distinct duplicate links across candidates | {res['duplicate_links_distinct']} |",
            f"| Candidates sharing a link | {res['candidates_sharing_links_count']} |",
            f"| Resumes flagged for prompt injection | {res['prompt_injection_flagged_count']} |",
            "",
        ]
    )

    if res["malformed_link_reasons"]:
        lines.append("**Malformed link reasons (resume count):**")
        lines.append("")
        for reason, count in res["malformed_link_reasons"].items():
            lines.append(f"- `{reason}`: {count}")
        lines.append("")

    if res["prompt_injection_patterns"]:
        lines.append("**Prompt-injection patterns flagged in resumes (resume count):**")
        lines.append("")
        for pat, count in res["prompt_injection_patterns"].items():
            lines.append(f"- `{pat}`: {count}")
        lines.append("")

    lines.extend(
        [
            "### Candidates Form, Sprints & Inbox Distributions",
            "",
            f"- **Duplicate form emails:** {cand['duplicate_form_emails_count']}",
            f"- **Form CGPA range:** {cand['cgpa_min']} to {cand['cgpa_max']}",
            f"- **Batch distribution:** {cand['batch_distribution']}",
            f"- **Availability distribution:** {cand['available_from_distribution']}",
            f"- **Sprint distribution:** {spr['sprint_distribution']}",
            f"- **Sprint score range:** {spr['score_min']} to {spr['score_max']}",
            f"- **Candidates without sprint record:** {spr['candidates_without_sprint']}",
            f"- **Inbox channels:** {inb['channel_distribution']}",
            f"- **Inbox sender types:** {inb['from_type_distribution']}",
            f"- **Inbox prompt-injection flags:** {inb['prompt_injection_flagged_count']}",
            f"- **Malformed records captured:** {report.anomalies['malformed_records']['total']}",
            "",
            "## Warnings",
            "",
        ]
    )
    if report.warnings:
        for w in report.warnings:
            lines.append(f"- **`{w.check_id}`** ({w.count}): {w.message}")
    else:
        lines.append("- None.")

    lines.extend(["", "## Failures", ""])
    if report.failures:
        for f in report.failures:
            lines.append(f"- **`{f.check_id}`** ({f.count}): {f.message}")
    else:
        lines.append("- None.")

    lines.append("")
    return "\n".join(lines)


def write_audit_reports(
    report: DataQualityAuditReport,
    reports_dir: Path,
) -> tuple[Path, Path]:
    """Write ``data_quality_audit.json`` and ``data_quality_audit.md``."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / "data_quality_audit.json"
    md_path = reports_dir / "data_quality_audit.md"

    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_audit_markdown(report), encoding="utf-8")
    return json_path, md_path


def run_phase1_pipeline(
    *,
    data_dir: Path,
    db_path: Path,
    reports_dir: Path,
    audit_only: bool = False,
) -> tuple[DataQualityAuditReport, dict[str, int] | None]:
    """Execute Phase 1 parsing, validation, optional DuckDB load, and report generation."""
    bundle, report = load_and_audit_dataset(data_dir)
    table_counts: dict[str, int] | None = None
    if not audit_only:
        table_counts = ingest_dataset_transactional(db_path, bundle)
    write_audit_reports(report, reports_dir)
    return report, table_counts
