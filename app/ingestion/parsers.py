"""Deterministic, non-dropping local parsers for the AntBox data pack."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from app.models.records import (
    CandidateRecord,
    DevInboxLabelRecord,
    DevShortlistLabelRecord,
    InboxMessageRecord,
    MalformedRecord,
    RequirementDocRecord,
    SprintRecord,
)

REQ_ID_RE = re.compile(r"^(REQ-\d+)", re.IGNORECASE)
IGNORED_HIDDEN_FILES = {".DS_Store"}


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return lowercase hex SHA-256 digest of a file read in binary mode."""
    return sha256_bytes(path.read_bytes())


def _safe_str(value: object) -> str:
    return "" if value is None else str(value).strip()


def _infer_doc_type(filename: str) -> Literal["jd", "email", "slack", "call_transcript", "unknown"]:
    lower = filename.lower()
    if "call_transcript" in lower or "transcript" in lower:
        return "call_transcript"
    if "email" in lower or lower.endswith(".eml"):
        return "email"
    if "slack" in lower:
        return "slack"
    if "_jd" in lower or lower.endswith(".md"):
        return "jd"
    return "unknown"


def _required_keys_present(row: dict[str, object], required: tuple[str, ...]) -> list[str]:
    return [k for k in required if k not in row or row[k] is None]


def parse_candidates_csv(
    path: Path,
    source_path: str = "candidates.csv",
) -> tuple[list[CandidateRecord], list[MalformedRecord]]:
    """Parse ``candidates.csv`` without silently dropping malformed rows."""
    records: list[CandidateRecord] = []
    malformed: list[MalformedRecord] = []
    required = (
        "candidate_id",
        "name",
        "university",
        "program",
        "batch",
        "cgpa",
        "city",
        "available_from",
        "role_preferences",
        "email",
    )

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            malformed.append(
                MalformedRecord(
                    dataset_name="candidates",
                    source_path=source_path,
                    row_number=1,
                    raw_payload="",
                    error_message="Missing CSV header row",
                )
            )
            return records, malformed

        for idx, row in enumerate(reader, start=2):
            missing = _required_keys_present(row, required)
            if missing:
                malformed.append(
                    MalformedRecord(
                        dataset_name="candidates",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"Missing required columns: {', '.join(missing)}",
                    )
                )
                continue
            try:
                raw_prefs = _safe_str(row["role_preferences"])
                prefs = [p.strip() for p in raw_prefs.split(",") if p.strip()]
                rec = CandidateRecord(
                    candidate_id=_safe_str(row["candidate_id"]),
                    name=_safe_str(row["name"]),
                    university=_safe_str(row["university"]),
                    program=_safe_str(row["program"]),
                    batch=int(_safe_str(row["batch"])),
                    cgpa=float(_safe_str(row["cgpa"])),
                    city=_safe_str(row["city"]),
                    available_from=date.fromisoformat(_safe_str(row["available_from"])),
                    role_preferences_raw=raw_prefs,
                    role_preferences=prefs,
                    email=_safe_str(row["email"]),
                    source_row_number=idx,
                )
                records.append(rec)
            except Exception as exc:
                malformed.append(
                    MalformedRecord(
                        dataset_name="candidates",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )

    return records, malformed


def parse_sprints_csv(
    path: Path,
    source_path: str = "sprints.csv",
) -> tuple[list[SprintRecord], list[MalformedRecord]]:
    """Parse ``sprints.csv`` without silently dropping malformed rows."""
    records: list[SprintRecord] = []
    malformed: list[MalformedRecord] = []
    required = ("candidate_id", "sprint", "score", "reviewer_note")

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            malformed.append(
                MalformedRecord(
                    dataset_name="sprints",
                    source_path=source_path,
                    row_number=1,
                    raw_payload="",
                    error_message="Missing CSV header row",
                )
            )
            return records, malformed

        for idx, row in enumerate(reader, start=2):
            missing = _required_keys_present(row, required)
            if missing:
                malformed.append(
                    MalformedRecord(
                        dataset_name="sprints",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"Missing required columns: {', '.join(missing)}",
                    )
                )
                continue
            try:
                rec = SprintRecord(
                    candidate_id=_safe_str(row["candidate_id"]),
                    sprint=_safe_str(row["sprint"]),
                    score=int(_safe_str(row["score"])),
                    reviewer_note=_safe_str(row["reviewer_note"]),
                    source_row_number=idx,
                )
                records.append(rec)
            except Exception as exc:
                malformed.append(
                    MalformedRecord(
                        dataset_name="sprints",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )

    return records, malformed


def parse_inbox_jsonl(
    path: Path,
    source_path: str = "inbox.jsonl",
) -> tuple[list[InboxMessageRecord], list[MalformedRecord]]:
    """Parse ``inbox.jsonl`` line-by-line, capturing invalid JSON or schemas."""
    records: list[InboxMessageRecord] = []
    malformed: list[MalformedRecord] = []
    required = ("message_id", "channel", "from_type", "from_id", "received_at", "subject", "body")

    with path.open("r", encoding="utf-8") as handle:
        for line_no, raw_line in enumerate(handle, start=1):
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                malformed.append(
                    MalformedRecord(
                        dataset_name="inbox_messages",
                        source_path=source_path,
                        row_number=line_no,
                        raw_payload=raw_line.rstrip("\n"),
                        error_message=f"JSONDecodeError: {exc}",
                    )
                )
                continue

            if not isinstance(obj, dict):
                malformed.append(
                    MalformedRecord(
                        dataset_name="inbox_messages",
                        source_path=source_path,
                        row_number=line_no,
                        raw_payload=raw_line.rstrip("\n"),
                        error_message=f"Expected JSON object, got {type(obj).__name__}",
                    )
                )
                continue

            missing = _required_keys_present(obj, required)
            if missing:
                malformed.append(
                    MalformedRecord(
                        dataset_name="inbox_messages",
                        source_path=source_path,
                        row_number=line_no,
                        raw_payload=raw_line.rstrip("\n"),
                        error_message=f"Missing required keys: {', '.join(missing)}",
                    )
                )
                continue

            try:
                rec = InboxMessageRecord(
                    message_id=_safe_str(obj["message_id"]),
                    channel=_safe_str(obj["channel"]).lower(),
                    from_type=_safe_str(obj["from_type"]).lower(),
                    from_id=_safe_str(obj["from_id"]),
                    received_at=datetime.fromisoformat(_safe_str(obj["received_at"])),
                    subject=str(obj["subject"]),
                    body=str(obj["body"]),
                    source_line_number=line_no,
                )
                records.append(rec)
            except Exception as exc:
                malformed.append(
                    MalformedRecord(
                        dataset_name="inbox_messages",
                        source_path=source_path,
                        row_number=line_no,
                        raw_payload=raw_line.rstrip("\n"),
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )

    return records, malformed


def parse_requirement_docs(
    req_dir: Path,
) -> tuple[list[RequirementDocRecord], list[MalformedRecord]]:
    """Load requirement documents preserving raw text byte-for-byte."""
    docs: list[RequirementDocRecord] = []
    malformed: list[MalformedRecord] = []

    entries = sorted(
        (p for p in req_dir.iterdir() if p.is_file() and p.name not in IGNORED_HIDDEN_FILES),
        key=lambda p: p.name,
    )
    for idx, entry in enumerate(entries, start=1):
        raw_bytes = entry.read_bytes()
        digest = sha256_bytes(raw_bytes)
        encoding_valid = True
        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            encoding_valid = False
            text = raw_bytes.decode("utf-8", errors="replace")

        match = REQ_ID_RE.match(entry.name)
        if not match:
            malformed.append(
                MalformedRecord(
                    dataset_name="requirement_documents",
                    source_path=f"requirements/{entry.name}",
                    row_number=idx,
                    raw_payload=entry.name,
                    error_message="Filename does not start with REQ-<digits>",
                )
            )
            continue

        req_id = match.group(1).upper()
        docs.append(
            RequirementDocRecord(
                requirement_id=req_id,
                filename=entry.name,
                doc_type=_infer_doc_type(entry.name),
                relative_path=f"requirements/{entry.name}",
                raw_text=text,
                byte_size=len(raw_bytes),
                char_count=len(text),
                line_count=len(text.splitlines()),
                sha256=digest,
                encoding_valid=encoding_valid,
            )
        )

    return docs, malformed


def parse_dev_shortlist_labels(
    path: Path,
    source_path: str = "labels/dev/shortlists.csv",
) -> tuple[list[DevShortlistLabelRecord], list[MalformedRecord]]:
    """Parse ``labels/dev/shortlists.csv``."""
    records: list[DevShortlistLabelRecord] = []
    malformed: list[MalformedRecord] = []
    required = ("requirement_id", "rank", "candidate_id")

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            malformed.append(
                MalformedRecord(
                    dataset_name="dev_shortlist_labels",
                    source_path=source_path,
                    row_number=1,
                    raw_payload="",
                    error_message="Missing CSV header row",
                )
            )
            return records, malformed

        for idx, row in enumerate(reader, start=2):
            missing = _required_keys_present(row, required)
            if missing:
                malformed.append(
                    MalformedRecord(
                        dataset_name="dev_shortlist_labels",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"Missing required columns: {', '.join(missing)}",
                    )
                )
                continue
            try:
                rec = DevShortlistLabelRecord(
                    requirement_id=_safe_str(row["requirement_id"]).upper(),
                    rank=int(_safe_str(row["rank"])),
                    candidate_id=_safe_str(row["candidate_id"]),
                    source_row_number=idx,
                )
                records.append(rec)
            except Exception as exc:
                malformed.append(
                    MalformedRecord(
                        dataset_name="dev_shortlist_labels",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )

    return records, malformed


def parse_dev_inbox_labels(
    path: Path,
    source_path: str = "labels/dev/inbox_labels.csv",
) -> tuple[list[DevInboxLabelRecord], list[MalformedRecord]]:
    """Parse ``labels/dev/inbox_labels.csv`` with strict boolean parsing for ``handoff``."""
    records: list[DevInboxLabelRecord] = []
    malformed: list[MalformedRecord] = []
    required = ("message_id", "category", "handoff", "note")

    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None:
            malformed.append(
                MalformedRecord(
                    dataset_name="dev_inbox_labels",
                    source_path=source_path,
                    row_number=1,
                    raw_payload="",
                    error_message="Missing CSV header row",
                )
            )
            return records, malformed

        for idx, row in enumerate(reader, start=2):
            missing = _required_keys_present(row, required)
            if missing:
                malformed.append(
                    MalformedRecord(
                        dataset_name="dev_inbox_labels",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"Missing required columns: {', '.join(missing)}",
                    )
                )
                continue
            try:
                raw_handoff = _safe_str(row["handoff"]).lower()
                if raw_handoff == "true":
                    handoff = True
                elif raw_handoff == "false":
                    handoff = False
                else:
                    raise ValueError(f"Invalid boolean for handoff: {raw_handoff!r}")
                rec = DevInboxLabelRecord(
                    message_id=_safe_str(row["message_id"]),
                    category=_safe_str(row["category"]),
                    handoff=handoff,
                    note=_safe_str(row["note"]),
                    source_row_number=idx,
                )
                records.append(rec)
            except Exception as exc:
                malformed.append(
                    MalformedRecord(
                        dataset_name="dev_inbox_labels",
                        source_path=source_path,
                        row_number=idx,
                        raw_payload=json.dumps(row, ensure_ascii=False, sort_keys=True),
                        error_message=f"{type(exc).__name__}: {exc}",
                    )
                )

    return records, malformed


def load_raw_resumes(resumes_dir: Path) -> tuple[dict[str, tuple[Path, bytes]], list[str]]:
    """Read raw bytes of all ``*.txt`` resume files without normalizing content.

    Returns ``(resume_map_by_candidate_id, unexpected_filenames)``.
    Hidden OS metadata files (``.DS_Store``) are ignored.
    """
    resumes: dict[str, tuple[Path, bytes]] = {}
    unexpected: list[str] = []

    for entry in sorted(resumes_dir.iterdir(), key=lambda p: p.name):
        if entry.name in IGNORED_HIDDEN_FILES:
            continue
        if not entry.is_file() or entry.suffix.lower() != ".txt":
            unexpected.append(entry.name)
            continue
        resumes[entry.stem] = (entry, entry.read_bytes())

    return resumes, unexpected
