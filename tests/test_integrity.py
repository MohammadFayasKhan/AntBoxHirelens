"""Tests for dataset referential integrity and real data-pack reconciliation."""

from __future__ import annotations

from pathlib import Path

from app.ingestion.pipeline import load_and_audit_dataset


def _check_map(report) -> dict[str, object]:
    return {c.check_id: c for c in report.integrity_checks}


def test_mini_pack_passes_all_integrity_checks(mini_data_pack: Path) -> None:
    _, report = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    checks = _check_map(report)
    assert report.failures == []
    assert checks["candidate_ids_unique"].status == "pass"
    assert checks["resume_candidate_reconciliation"].status == "pass"
    assert checks["sprint_candidate_integrity"].status == "pass"
    assert checks["inbox_message_integrity"].status == "pass"
    assert checks["requirement_documents_complete"].status == "pass"
    assert checks["dev_shortlist_labels_integrity"].status == "pass"
    assert checks["dev_inbox_labels_integrity"].status == "pass"


def test_duplicate_candidate_id_detected(mini_data_pack: Path) -> None:
    cand_file = mini_data_pack / "candidates.csv"
    cand_file.write_text(
        cand_file.read_text(encoding="utf-8")
        + 'T001,Dup One,Test Univ,B.Tech CS,2028,8.5,Bengaluru,2027-01-01,"AI",dup@example.test\n',
        encoding="utf-8",
    )
    _, report = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    check = _check_map(report)["candidate_ids_unique"]
    assert check.status == "fail"
    assert check.count == 1


def test_orphan_and_missing_resume_detected(mini_data_pack: Path) -> None:
    (mini_data_pack / "resumes" / "T002.txt").unlink()
    (mini_data_pack / "resumes" / "ORPHAN99.txt").write_text("orphan", encoding="utf-8")
    _, report = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    check = _check_map(report)["resume_candidate_reconciliation"]
    assert check.status == "fail"
    assert check.details["missing_resumes"] == 1
    assert check.details["orphan_resumes"] == 1


def test_sprint_duplicate_and_invalid_fk_detected(mini_data_pack: Path) -> None:
    sprints = mini_data_pack / "sprints.csv"
    sprints.write_text(
        sprints.read_text(encoding="utf-8")
        + "T001,AI sprint,88,Dup sprint\n"
        + "MISSING99,Backend sprint,70,Bad FK\n",
        encoding="utf-8",
    )
    _, report = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    check = _check_map(report)["sprint_candidate_integrity"]
    assert check.status == "fail"
    assert check.details["duplicate_sprint_candidate_ids"] == 1
    assert check.details["invalid_sprint_candidate_refs"] == 1


def test_inbox_duplicate_and_bad_sender_detected(mini_data_pack: Path) -> None:
    inbox = mini_data_pack / "inbox.jsonl"
    inbox.write_text(
        inbox.read_text(encoding="utf-8")
        + '{"message_id":"M001","channel":"email","from_type":"student","from_id":"NO_SUCH",'
        '"received_at":"2026-12-02T10:00:00+05:30","subject":"X","body":"Y"}\n',
        encoding="utf-8",
    )
    _, report = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    check = _check_map(report)["inbox_message_integrity"]
    assert check.status == "fail"
    assert check.details["duplicate_message_ids"] == 1
    assert check.details["invalid_student_sender_refs"] == 1


def test_invalid_label_references_detected(mini_data_pack: Path) -> None:
    sl = mini_data_pack / "labels" / "dev" / "shortlists.csv"
    sl.write_text(
        sl.read_text(encoding="utf-8") + "REQ-99,1,NO_CAND\n",
        encoding="utf-8",
    )
    il = mini_data_pack / "labels" / "dev" / "inbox_labels.csv"
    il.write_text(
        il.read_text(encoding="utf-8") + "M999,other,false,Unknown msg\n",
        encoding="utf-8",
    )
    _, report = load_and_audit_dataset(mini_data_pack, expected_requirement_count=2)
    checks = _check_map(report)
    assert checks["dev_shortlist_labels_integrity"].status == "fail"
    assert checks["dev_shortlist_labels_integrity"].details["invalid_req_refs"] == 1
    assert checks["dev_shortlist_labels_integrity"].details["invalid_candidate_refs"] == 1
    assert checks["dev_inbox_labels_integrity"].status == "fail"
    assert checks["dev_inbox_labels_integrity"].details["invalid_message_refs"] == 1


def test_real_data_pack_reconciles_with_zero_integrity_failures(real_data_dir: Path) -> None:
    bundle, report = load_and_audit_dataset(real_data_dir, expected_requirement_count=8)
    assert report.failures == []
    assert report.dataset_counts == {
        "candidates": 300,
        "resumes": 300,
        "sprints": 180,
        "inbox_messages": 120,
        "requirement_documents": 8,
        "dev_shortlist_labels": 39,
        "dev_inbox_labels": 60,
        "source_files_hashed": 313,
        "malformed_records": 0,
    }
    assert len(bundle.candidates) == 300
    assert len(bundle.resume_metadata) == 300
