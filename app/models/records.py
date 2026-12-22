"""Strict Pydantic v2 schemas for Phase 1 ingestion and aggregate auditing."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    """Base model forbidding unexpected fields and trimming surprises."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class CandidateRecord(StrictModel):
    candidate_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    university: str = Field(min_length=1)
    program: str = Field(min_length=1)
    batch: int = Field(ge=2000, le=2100)
    cgpa: float = Field(ge=0.0, le=10.0)
    city: str = Field(min_length=1)
    available_from: date
    role_preferences_raw: str
    role_preferences: list[str]
    email: str = Field(min_length=3)
    source_row_number: int = Field(ge=1)


class SprintRecord(StrictModel):
    candidate_id: str = Field(min_length=1)
    sprint: str = Field(min_length=1)
    score: int = Field(ge=0, le=100)
    reviewer_note: str
    source_row_number: int = Field(ge=1)


class InboxMessageRecord(StrictModel):
    message_id: str = Field(min_length=1)
    channel: str = Field(min_length=1)
    from_type: str = Field(min_length=1)
    from_id: str = Field(min_length=1)
    received_at: datetime
    subject: str
    body: str
    source_line_number: int = Field(ge=1)


class RequirementDocRecord(StrictModel):
    requirement_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    doc_type: Literal["jd", "email", "slack", "call_transcript", "unknown"]
    relative_path: str = Field(min_length=1)
    raw_text: str
    byte_size: int = Field(ge=0)
    char_count: int = Field(ge=0)
    line_count: int = Field(ge=0)
    sha256: str = Field(min_length=64, max_length=64)
    encoding_valid: bool


class ResumeMetadataRecord(StrictModel):
    """Per-resume file metadata and deterministic quality/anomaly flags (no raw text)."""

    candidate_id: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    byte_size: int = Field(ge=0)
    char_count: int = Field(ge=0)
    stripped_char_count: int = Field(ge=0)
    line_count: int = Field(ge=0)
    non_empty_line_count: int = Field(ge=0)
    sha256: str = Field(min_length=64, max_length=64)
    encoding_valid: bool

    is_empty: bool
    is_nearly_empty: bool
    missing_standard_sections: bool

    extracted_email_count: int = Field(ge=0)
    email_mismatch_with_form: bool
    email_shared_with_other_candidate: bool

    extracted_cgpa: float | None = None
    cgpa_found_count: int = Field(ge=0)
    cgpa_mismatch_with_form: bool
    cgpa_abs_diff: float | None = None

    extracted_link_count: int = Field(ge=0)
    has_malformed_link: bool
    malformed_link_reasons: list[str] = Field(default_factory=list)
    has_duplicate_link: bool

    prompt_injection_flagged: bool
    prompt_injection_patterns: list[str] = Field(default_factory=list)


class DevShortlistLabelRecord(StrictModel):
    requirement_id: str = Field(min_length=1)
    rank: int = Field(ge=1)
    candidate_id: str = Field(min_length=1)
    source_row_number: int = Field(ge=1)


class DevInboxLabelRecord(StrictModel):
    message_id: str = Field(min_length=1)
    category: str = Field(min_length=1)
    handoff: bool
    note: str
    source_row_number: int = Field(ge=1)


class SourceFileManifestRecord(StrictModel):
    relative_path: str = Field(min_length=1)
    dataset_name: str = Field(min_length=1)
    byte_size: int = Field(ge=0)
    sha256: str = Field(min_length=64, max_length=64)
    record_count: int | None = Field(default=None, ge=0)


class MalformedRecord(StrictModel):
    dataset_name: str = Field(min_length=1)
    source_path: str = Field(min_length=1)
    row_number: int = Field(ge=1)
    raw_payload: str
    error_message: str = Field(min_length=1)


class AuditCheckResult(StrictModel):
    check_id: str = Field(min_length=1)
    category: str = Field(min_length=1)
    status: Literal["pass", "warning", "fail"]
    message: str = Field(min_length=1)
    count: int = Field(default=0, ge=0)
    details: dict[str, Any] = Field(default_factory=dict)


class DataQualityAuditReport(StrictModel):
    """Strictly aggregate, zero-PII data quality audit report."""

    schema_version: str
    dataset_fingerprint_sha256: str = Field(min_length=64, max_length=64)
    dataset_counts: dict[str, int]
    source_manifest_summary: dict[str, Any]
    integrity_checks: list[AuditCheckResult]
    anomalies: dict[str, Any]
    warnings: list[AuditCheckResult]
    failures: list[AuditCheckResult]
    summary: dict[str, Any]


@dataclass(frozen=True)
class IngestedDatasetBundle:
    """In-memory container of validated records and metadata ready for DuckDB load."""

    schema_version: str
    dataset_fingerprint_sha256: str
    candidates: list[CandidateRecord]
    sprints: list[SprintRecord]
    inbox_messages: list[InboxMessageRecord]
    requirement_docs: list[RequirementDocRecord]
    resume_metadata: list[ResumeMetadataRecord]
    dev_shortlist_labels: list[DevShortlistLabelRecord]
    dev_inbox_labels: list[DevInboxLabelRecord]
    source_manifest: list[SourceFileManifestRecord]
    malformed_records: list[MalformedRecord]
