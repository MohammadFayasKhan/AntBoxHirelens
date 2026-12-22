"""Tests for deterministic parsers and byte-for-byte preservation."""

from __future__ import annotations

import hashlib
from datetime import date, datetime
from pathlib import Path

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


def test_parse_valid_candidates_and_types(mini_data_pack: Path) -> None:
    records, malformed = parse_candidates_csv(mini_data_pack / "candidates.csv")
    assert len(records) == 5
    assert malformed == []
    first = records[0]
    assert first.candidate_id == "T001"
    assert first.batch == 2028
    assert first.cgpa == 8.5
    assert first.available_from == date(2027, 1, 1)
    assert first.role_preferences == ["AI", "Backend"]


def test_parse_candidates_captures_malformed_row_without_dropping(tmp_path: Path) -> None:
    csv_path = tmp_path / "candidates.csv"
    csv_path.write_text(
        "candidate_id,name,university,program,batch,cgpa,city,available_from,role_preferences,email\n"
        "T001,Good User,Univ,CS,2028,8.1,City,2027-01-01,AI,good@example.test\n"
        "T002,Bad User,Univ,CS,not_a_year,12.5,City,bad-date,AI,bad@example.test\n",
        encoding="utf-8",
    )
    records, malformed = parse_candidates_csv(csv_path)
    assert len(records) == 1
    assert len(malformed) == 1
    assert malformed[0].row_number == 3
    assert malformed[0].dataset_name == "candidates"


def test_parse_sprints_valid_and_malformed(tmp_path: Path) -> None:
    csv_path = tmp_path / "sprints.csv"
    csv_path.write_text(
        "candidate_id,sprint,score,reviewer_note\n"
        "T001,AI sprint,95,Great\n"
        "T002,AI sprint,150,Out of range\n",
        encoding="utf-8",
    )
    records, malformed = parse_sprints_csv(csv_path)
    assert len(records) == 1
    assert len(malformed) == 1
    assert malformed[0].row_number == 3


def test_parse_inbox_jsonl_captures_bad_json_and_bad_timestamp(tmp_path: Path) -> None:
    path = tmp_path / "inbox.jsonl"
    path.write_text(
        '{"message_id":"M1","channel":"email","from_type":"student","from_id":"T001",'
        '"received_at":"2026-12-01T10:00:00+05:30","subject":"Hi","body":"Hello"}\n'
        "{not valid json}\n"
        '{"message_id":"M2","channel":"email","from_type":"student","from_id":"T001",'
        '"received_at":"not-a-timestamp","subject":"Hi","body":"Hello"}\n',
        encoding="utf-8",
    )
    records, malformed = parse_inbox_jsonl(path)
    assert len(records) == 1
    assert isinstance(records[0].received_at, datetime)
    assert len(malformed) == 2
    assert [m.row_number for m in malformed] == [2, 3]


def test_parse_requirement_docs_preserves_bytes(mini_data_pack: Path) -> None:
    docs, malformed = parse_requirement_docs(mini_data_pack / "requirements")
    assert malformed == []
    assert len(docs) == 2
    assert docs[0].requirement_id == "REQ-01"
    assert docs[0].doc_type == "jd"
    assert docs[1].requirement_id == "REQ-02"
    assert docs[1].doc_type == "email"
    raw = (mini_data_pack / "requirements" / "REQ-01_jd.md").read_bytes()
    assert docs[0].sha256 == hashlib.sha256(raw).hexdigest()
    assert docs[0].raw_text.encode("utf-8") == raw


def test_parse_dev_labels_strict_boolean(tmp_path: Path) -> None:
    sl_path = tmp_path / "shortlists.csv"
    sl_path.write_text("requirement_id,rank,candidate_id\nREQ-01,1,T001\n", encoding="utf-8")
    sl_rows, sl_bad = parse_dev_shortlist_labels(sl_path)
    assert len(sl_rows) == 1
    assert sl_bad == []

    il_path = tmp_path / "inbox_labels.csv"
    il_path.write_text(
        "message_id,category,handoff,note\n"
        "M1,other,true,ok\n"
        "M2,other,maybe,bad bool\n",
        encoding="utf-8",
    )
    il_rows, il_bad = parse_dev_inbox_labels(il_path)
    assert len(il_rows) == 1
    assert il_rows[0].handoff is True
    assert len(il_bad) == 1


def test_load_raw_resumes_ignores_ds_store_and_flags_unexpected(mini_data_pack: Path) -> None:
    (mini_data_pack / "resumes" / ".DS_Store").write_bytes(b"\x00\x01")
    (mini_data_pack / "resumes" / "stray.pdf").write_bytes(b"%PDF")
    resumes, unexpected = load_raw_resumes(mini_data_pack / "resumes")
    assert len(resumes) == 5
    assert unexpected == ["stray.pdf"]
    target = mini_data_pack / "resumes" / "T001.txt"
    assert sha256_bytes(resumes["T001"][1]) == sha256_file(target)
