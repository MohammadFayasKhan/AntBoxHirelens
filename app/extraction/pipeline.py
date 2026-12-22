"""Batch Phase 2 extraction pipeline and zero-PII aggregate report generator."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path

from app.config import Settings
from app.database.profile_store import save_profiles_transactional
from app.extraction.extractor import extract_resume_profile
from app.extraction.quality import FIELD_CONFIDENCE_WEIGHTS, build_cross_reference_index
from app.ingestion.parsers import load_raw_resumes, parse_candidates_csv, sha256_bytes
from app.ingestion.validators import compute_dataset_fingerprint
from app.models.profiles import (
    PROFILE_SCHEMA_VERSION,
    ResumeExtractionReport,
    ResumeProfile,
)
from app.models.records import SourceFileManifestRecord
from app.services.llm_client import (
    BaseResumeLLMClient,
    create_resume_llm_client,
    load_extraction_prompt,
)

# Confidence histogram buckets used for the aggregate report.
CONFIDENCE_BUCKETS: tuple[tuple[str, float, float], ...] = (
    ("0.00-0.49", 0.00, 0.50),
    ("0.50-0.69", 0.50, 0.70),
    ("0.70-0.84", 0.70, 0.85),
    ("0.85-1.00", 0.85, 1.01),
)


def _compute_run_key(
    *,
    dataset_fingerprint: str,
    provider_name: str,
    model_name: str,
    prompt_sha256: str,
    min_profile_confidence: float,
    min_field_confidence: float,
) -> str:
    payload = (
        f"{dataset_fingerprint}|{PROFILE_SCHEMA_VERSION}|{provider_name}|{model_name}|"
        f"{prompt_sha256}|{min_profile_confidence:.4f}|{min_field_confidence:.4f}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _bucket_confidences(scores: list[float]) -> dict[str, int]:
    distribution: dict[str, int] = {label: 0 for label, _, _ in CONFIDENCE_BUCKETS}
    for score in scores:
        for label, low, high in CONFIDENCE_BUCKETS:
            if low <= score < high:
                distribution[label] += 1
                break
    return distribution


def build_extraction_report(
    *,
    profiles: list[ResumeProfile],
    run_key: str,
    dataset_fingerprint: str,
    provider_name: str,
    model_name: str,
    prompt_version: str,
    prompt_sha256: str,
    settings: Settings,
) -> ResumeExtractionReport:
    """Build a strictly aggregate, zero-PII extraction report from profiles."""
    total = len(profiles)
    status_counts = dict(sorted(Counter(p.extraction_status for p in profiles).items()))

    total_spans = sum(p.processing.evidence_spans_total for p in profiles)
    verified_spans = sum(p.processing.evidence_spans_verified for p in profiles)
    rejected_spans = sum(p.processing.evidence_spans_rejected for p in profiles)
    validation_rate = round(verified_spans / total_spans, 6) if total_spans else 1.0

    total_skills = sum(len(p.skills) for p in profiles)
    demonstrated_skills = sum(sum(1 for s in p.skills if s.is_demonstrated) for p in profiles)
    listed_only_skills = total_skills - demonstrated_skills
    total_projects = sum(len(p.projects) for p in profiles)
    total_internships = sum(len(p.internships) for p in profiles)
    total_links = sum(len(p.links) for p in profiles)

    scores = [p.overall_confidence for p in profiles]
    sorted_scores = sorted(scores)
    median_score = (
        sorted_scores[len(sorted_scores) // 2]
        if sorted_scores
        else 0.0
    )

    per_field_avgs: dict[str, float] = {}
    for field_name in FIELD_CONFIDENCE_WEIGHTS:
        vals = [
            fc.score
            for p in profiles
            for fc in p.field_confidences
            if fc.field_name == field_name
        ]
        per_field_avgs[field_name] = round(sum(vals) / len(vals), 4) if vals else 0.0

    review_profiles = [p for p in profiles if p.needs_human_review]
    review_reason_counts: Counter[str] = Counter()
    anomaly_flag_counts: Counter[str] = Counter()
    for p in profiles:
        seen_codes = {flag.flag_code for flag in p.quality_flags}
        for code in seen_codes:
            anomaly_flag_counts[code] += 1
        if p.needs_human_review:
            seen_reason_keys = {reason.split(": ", 1)[0] for reason in p.review_reasons}
            for key in seen_reason_keys:
                review_reason_counts[key] += 1

    llm_calls = sum(1 for p in profiles if p.processing.llm_called)
    pii_redacted_calls = sum(
        1 for p in profiles if p.processing.llm_called and p.processing.pii_redacted_for_llm
    )
    latencies = sorted(p.processing.latency_ms for p in profiles)
    total_latency_ms = round(sum(latencies), 2)
    p95_latency_ms = latencies[int(0.95 * (len(latencies) - 1))] if latencies else 0.0

    return ResumeExtractionReport(
        schema_version=PROFILE_SCHEMA_VERSION,
        run_key=run_key,
        dataset_fingerprint_sha256=dataset_fingerprint,
        provider_name=provider_name,
        model_name=model_name,
        prompt_version=prompt_version,
        prompt_sha256=prompt_sha256,
        confidence_methodology={
            "type": "heuristic_weighted_score",
            "statistically_calibrated": False,
            "weights": FIELD_CONFIDENCE_WEIGHTS,
            "min_profile_confidence": settings.min_profile_confidence,
            "min_field_confidence": settings.min_field_confidence,
            "note": (
                "Initial confidence scores are transparent engineering heuristics, not "
                "statistically calibrated probabilities."
            ),
        },
        totals={
            "profiles_processed": total,
            "llm_calls_made": llm_calls,
            "llm_calls_skipped_unusable": total - llm_calls,
            "skills_extracted_total": total_skills,
            "skills_demonstrated": demonstrated_skills,
            "skills_listed_only": listed_only_skills,
            "projects_extracted": total_projects,
            "internships_extracted": total_internships,
            "links_extracted": total_links,
            "review_queue_count": len(review_profiles),
            "total_latency_ms_rounded": int(round(total_latency_ms)),
        },
        status_breakdown=status_counts,
        field_completeness={
            "with_skills": sum(1 for p in profiles if p.skills),
            "with_demonstrated_skills": sum(
                1 for p in profiles if any(s.is_demonstrated for s in p.skills)
            ),
            "with_projects": sum(1 for p in profiles if p.projects),
            "with_internships": sum(1 for p in profiles if p.internships),
            "with_links": sum(1 for p in profiles if p.links),
            "with_resume_cgpa": sum(1 for p in profiles if p.cgpa.resume_cgpa is not None),
            "with_cgpa_mismatch": sum(1 for p in profiles if p.cgpa.has_mismatch),
            "p95_per_resume_latency_ms": round(p95_latency_ms, 3),
        },
        confidence_summary={
            "mean_overall_confidence": round(sum(scores) / len(scores), 4) if scores else 0.0,
            "median_overall_confidence": round(median_score, 4),
            "min_overall_confidence": round(min(scores), 4) if scores else 0.0,
            "max_overall_confidence": round(max(scores), 4) if scores else 0.0,
            "distribution": _bucket_confidences(scores),
            "mean_by_field": per_field_avgs,
        },
        evidence_validation={
            "spans_total": total_spans,
            "spans_verified_exact_slice": verified_spans,
            "provider_claims_rejected": rejected_spans,
            "exact_slice_validation_rate": validation_rate,
        },
        review_queue_summary={
            "total_in_review_queue": len(review_profiles),
            "auto_ready_count": total - len(review_profiles),
            "reason_code_counts": dict(sorted(review_reason_counts.items())),
        },
        anomalies_detected=dict(sorted(anomaly_flag_counts.items())),
        privacy_controls={
            "llm_calls_with_pii_redaction": pii_redacted_calls,
            "headers_and_contact_lines_excluded_from_llm": True,
            "injection_lines_excluded_from_llm": True,
            "dev_labels_used_during_extraction": False,
            "source_resumes_modified": False,
        },
        contains_pii=False,
    )


def render_extraction_markdown(report: ResumeExtractionReport) -> str:
    """Render a concise, strictly aggregate, zero-PII Markdown extraction report."""
    ev = report.evidence_validation
    fc = report.field_completeness
    cs = report.confidence_summary
    rq = report.review_queue_summary

    lines: list[str] = [
        "# Resume Extraction Report (Phase 2)",
        "",
        "> **Privacy Notice:** Strictly aggregate metrics only. No candidate names, emails, "
        "phone numbers, URLs, candidate IDs, or raw resume text are included.",
        "",
        "## Run Metadata",
        "",
        f"- **Schema version:** `{report.schema_version}`",
        f"- **Provider / model:** `{report.provider_name}` / `{report.model_name}`",
        f"- **Prompt version:** `{report.prompt_version}` (`{report.prompt_sha256[:12]}...`)",
        f"- **Dataset fingerprint:** `{report.dataset_fingerprint_sha256}`",
        f"- **Run key:** `{report.run_key[:16]}...`",
        f"- **Statistically calibrated:** `{report.confidence_methodology['statistically_calibrated']}` "
        "(heuristic weighted scores only)",
        f"- **Contains PII:** `{report.contains_pii}`",
        "",
        "## Extraction Totals & Status",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Profiles processed | {report.totals['profiles_processed']} |",
        f"| LLM calls made | {report.totals['llm_calls_made']} |",
        f"| LLM calls skipped (unusable) | {report.totals['llm_calls_skipped_unusable']} |",
        f"| Skills extracted (total) | {report.totals['skills_extracted_total']} |",
        f"| - Demonstrated (projects/experience) | {report.totals['skills_demonstrated']} |",
        f"| - Listed only (Skills section) | {report.totals['skills_listed_only']} |",
        f"| Projects extracted | {report.totals['projects_extracted']} |",
        f"| Internships / experience entries | {report.totals['internships_extracted']} |",
        f"| Links extracted | {report.totals['links_extracted']} |",
        f"| Routed to human review | {rq['total_in_review_queue']} |",
        f"| Ready (no review trigger) | {rq['auto_ready_count']} |",
        "",
        f"**Status breakdown:** `{report.status_breakdown}`",
        "",
        "## Evidence Span Validation",
        "",
        f"- **Total attached spans:** {ev['spans_total']}",
        f"- **Exact unmodified slice verified:** {ev['spans_verified_exact_slice']}",
        f"- **Provider claims rejected:** {ev['provider_claims_rejected']}",
        f"- **Exact-slice validation rate:** `{ev['exact_slice_validation_rate']:.4%}`",
        "",
        "## Field Completeness",
        "",
        "| Field | Resumes |",
        "| --- | ---: |",
        f"| With skills | {fc['with_skills']} |",
        f"| With demonstrated skills | {fc['with_demonstrated_skills']} |",
        f"| With projects | {fc['with_projects']} |",
        f"| With internships / experience | {fc['with_internships']} |",
        f"| With links | {fc['with_links']} |",
        f"| With resume CGPA | {fc['with_resume_cgpa']} |",
        f"| With CGPA mismatch (using lower value) | {fc['with_cgpa_mismatch']} |",
        "",
        "## Heuristic Confidence Summary (Not Calibrated)",
        "",
        f"- **Min / Median / Mean / Max:** {cs['min_overall_confidence']} / "
        f"{cs['median_overall_confidence']} / {cs['mean_overall_confidence']} / "
        f"{cs['max_overall_confidence']}",
        f"- **Thresholds:** profile ≥ `{report.confidence_methodology['min_profile_confidence']}`, "
        f"field ≥ `{report.confidence_methodology['min_field_confidence']}`",
        f"- **Distribution:** `{cs['distribution']}`",
        f"- **Mean by field:** `{cs['mean_by_field']}`",
        "",
        "## Human Review Queue Reasons (Profile Count)",
        "",
    ]

    if rq["reason_code_counts"]:
        for code, count in rq["reason_code_counts"].items():
            lines.append(f"- `{code}`: {count}")
    else:
        lines.append("- None.")

    lines.extend(["", "## Anomalies & Quality Flags Detected (Profile Count)", ""])
    if report.anomalies_detected:
        for code, count in report.anomalies_detected.items():
            lines.append(f"- `{code}`: {count}")
    else:
        lines.append("- None.")

    lines.extend(
        [
            "",
            "## Privacy & Safety Controls",
            "",
            f"- **PII-redacted LLM calls:** {report.privacy_controls['llm_calls_with_pii_redaction']} "
            f"/ {report.totals['llm_calls_made']}",
            "- **Headers/contact lines excluded from LLM prompts:** `True`",
            "- **Prompt-injection lines excluded from LLM prompts:** `True`",
            "- **Dev labels used during extraction:** `False`",
            "- **Original source files modified:** `False`",
            "",
        ]
    )
    return "\n".join(lines)


def write_extraction_reports(
    report: ResumeExtractionReport,
    reports_dir: Path,
) -> tuple[Path, Path]:
    """Write ``resume_extraction_report.json`` and ``resume_extraction_report.md``."""
    reports_dir.mkdir(parents=True, exist_ok=True)
    json_path = reports_dir / "resume_extraction_report.json"
    md_path = reports_dir / "resume_extraction_report.md"

    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_extraction_markdown(report), encoding="utf-8")
    return json_path, md_path


def run_resume_extraction_pipeline(
    *,
    data_dir: Path,
    db_path: Path,
    reports_dir: Path,
    prompts_dir: Path,
    settings: Settings,
    llm_client: BaseResumeLLMClient | None = None,
    write_db: bool = True,
) -> tuple[list[ResumeProfile], ResumeExtractionReport, dict[str, int] | None]:
    """Extract all candidate resumes into verified typed profiles and aggregate reports."""
    candidates_path = data_dir / "candidates.csv"
    resumes_dir = data_dir / "resumes"
    if not candidates_path.exists() or not resumes_dir.exists():
        raise FileNotFoundError(
            f"Data pack at {data_dir} must contain candidates.csv and resumes/ directory."
        )

    candidates, malformed = parse_candidates_csv(candidates_path)
    if malformed:
        raise ValueError(
            f"Refusing to run extraction with {len(malformed)} malformed candidate row(s)."
        )
    raw_resumes, _ = load_raw_resumes(resumes_dir)

    prompt_version, prompt_text, prompt_sha256 = load_extraction_prompt(prompts_dir)
    client = llm_client if llm_client is not None else create_resume_llm_client(settings)

    # Decode in memory once for local cross-candidate email/link/name checks.
    decoded_resumes: dict[str, str] = {}
    manifest: list[SourceFileManifestRecord] = [
        SourceFileManifestRecord(
            relative_path="candidates.csv",
            dataset_name="candidates",
            byte_size=candidates_path.stat().st_size,
            sha256=sha256_bytes(candidates_path.read_bytes()),
            record_count=len(candidates),
        )
    ]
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
        decoded_resumes[cid] = raw_bytes.decode("utf-8", errors="replace")

    dataset_fingerprint = compute_dataset_fingerprint(manifest)
    cross_ref = build_cross_reference_index(candidates, decoded_resumes)

    run_key = _compute_run_key(
        dataset_fingerprint=dataset_fingerprint,
        provider_name=client.provider_name,
        model_name=client.model_name,
        prompt_sha256=prompt_sha256,
        min_profile_confidence=settings.min_profile_confidence,
        min_field_confidence=settings.min_field_confidence,
    )

    profiles: list[ResumeProfile] = []
    for candidate in sorted(candidates, key=lambda c: c.candidate_id):
        if candidate.candidate_id not in raw_resumes:
            raise FileNotFoundError(
                f"Missing resume file for candidate {candidate.candidate_id} in {resumes_dir}"
            )
        path, raw_bytes = raw_resumes[candidate.candidate_id]
        profile = extract_resume_profile(
            candidate=candidate,
            source_file=f"resumes/{path.name}",
            raw_bytes=raw_bytes,
            cross_ref=cross_ref,
            llm_client=client,
            prompt_version=prompt_version,
            prompt_text=prompt_text,
            prompt_sha256=prompt_sha256,
            settings=settings,
        )
        profiles.append(profile)

    report = build_extraction_report(
        profiles=profiles,
        run_key=run_key,
        dataset_fingerprint=dataset_fingerprint,
        provider_name=client.provider_name,
        model_name=client.model_name,
        prompt_version=prompt_version,
        prompt_sha256=prompt_sha256,
        settings=settings,
    )

    table_counts: dict[str, int] | None = None
    if write_db:
        table_counts = save_profiles_transactional(
            db_path,
            profiles,
            run_key=run_key,
            dataset_fingerprint_sha256=dataset_fingerprint,
            provider_name=client.provider_name,
            model_name=client.model_name,
            prompt_version=prompt_version,
            prompt_sha256=prompt_sha256,
            summary_dict=report.totals,
        )

    write_extraction_reports(report, reports_dir)
    return profiles, report, table_counts
