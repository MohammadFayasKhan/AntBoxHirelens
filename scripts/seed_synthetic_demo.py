"""Seed a 100% synthetic DuckDB database for safe public/Docker demonstrations.

No real candidate names, emails, resumes, or AntBox dataset records are read or copied.
All records created here are clearly prefixed ``SYN`` and tagged synthetic.
"""

from __future__ import annotations

import csv
import json
import os
import shutil
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from app.agents.inbox_agent import InboxAgent
from app.agents.shortlist_agent import ShortlistAgent
from app.config import Settings
from app.database.duckdb_store import initialize_schema
from app.database.inbox_store import initialize_inbox_schema
from app.database.platform_store import initialize_platform_schema
from app.database.profile_store import initialize_profile_schema
from app.database.shortlist_store import initialize_shortlist_schema
from app.extraction.pipeline import run_resume_extraction_pipeline
from app.ingestion.parsers import sha256_bytes
from app.models.inbox import InboxMessage
from app.models.shortlist import ShortlistRequest
from app.services.auth import ensure_dev_users_seeded

SYNTHETIC_CANDIDATES = [
    (
        "SYN001",
        "Asha Demo",
        "Demo Institute of Technology",
        "B.Tech CSE",
        2028,
        8.6,
        "Bengaluru",
        "2027-01-05",
        "Python, FastAPI, PostgreSQL, Docker, LLM APIs",
    ),
    (
        "SYN002",
        "Rohan Demo",
        "Synthetic State University",
        "B.Tech AI",
        2028,
        8.1,
        "Bhubaneswar",
        "2027-01-02",
        "Python, SQL, PyTorch, RAG, evals",
    ),
    (
        "SYN003",
        "Meera Demo",
        "Example Engineering College",
        "B.Tech ECE",
        2028,
        7.2,
        "Pune",
        "2027-01-01",
        "Python, Flask, SQL, Redis",
    ),
    (
        "SYN004",
        "Kabir Demo",
        "Demo Institute of Technology",
        "B.Tech CSE",
        2027,
        8.9,
        "Cuttack",
        "2027-01-01",
        "TypeScript, React, Node.js, PostgreSQL",
    ),
    (
        "SYN005",
        "Tara Demo",
        "Synthetic State University",
        "B.Tech DS",
        2028,
        7.9,
        "Remote",
        "2027-01-10",
        "Python, Pandas, DuckDB, FastAPI, Docker",
    ),
]

SYNTHETIC_REQUIREMENTS = [
    (
        "REQ-DEMO-01",
        "demo_backend_jd.md",
        "jd",
        "# Backend AI Intern (Synthetic Demo)\nMust have: Python, FastAPI, PostgreSQL\nNice to have: Docker, LLM\nBatch 2028. CGPA 7.5+. Work remote. Start 2027-01-11.\n",
    ),
    (
        "REQ-DEMO-02",
        "demo_conflict_email.txt",
        "email",
        "# Platform Engineer (Synthetic Conflict)\nMust have: Python, SQL\nBatch 2028. CGPA 8.0 or above. On-site Bhubaneswar. Start 2027-01-18.\nNote: Remote is completely fine.\n",
    ),
]

SYNTHETIC_INBOX = [
    InboxMessage(
        message_id="DEMO-M01",
        channel="email",
        from_type="student",
        from_id="SYN001",
        received_at=datetime(2026, 12, 10, 9, 0, tzinfo=UTC),
        subject="Interview slot",
        body="I have a lab clash tomorrow, could we reschedule my interview slot?",
    ),
    InboxMessage(
        message_id="DEMO-M02",
        channel="whatsapp",
        from_type="student",
        from_id="SYN002",
        received_at=datetime(2026, 12, 10, 10, 0, tzinfo=UTC),
        subject="",
        body="Hi, I uploaded my transcript PDF for verification.",
    ),
    InboxMessage(
        message_id="DEMO-M03",
        channel="email",
        from_type="student",
        from_id="SYN003",
        received_at=datetime(2026, 12, 10, 11, 0, tzinfo=UTC),
        subject="Stipend question",
        body="Is the monthly stipend negotiable?",
    ),
    InboxMessage(
        message_id="DEMO-M04",
        channel="email",
        from_type="student",
        from_id="SYN004",
        received_at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
        subject="Follow-up",
        body="With due respect, I was told I would hear back and kindly explain why there is still no update.",
    ),
    InboxMessage(
        message_id="DEMO-M05",
        channel="whatsapp",
        from_type="student",
        from_id="SYN005",
        received_at=datetime(2026, 12, 10, 13, 0, tzinfo=UTC),
        subject="",
        body="Checking on my application status and next steps.",
    ),
    InboxMessage(
        message_id="DEMO-M06",
        channel="email",
        from_type="student",
        from_id="SYN001",
        received_at=datetime(2026, 12, 10, 14, 0, tzinfo=UTC),
        subject="Medical note",
        body="I was admitted to the hospital with a fever and need to shift my interview.",
    ),
]


def seed_synthetic_demo_db(
    output_db_path: Path, prompts_dir: Path = Path("prompts")
) -> dict[str, int]:
    """Create a fresh, self-contained synthetic demo DuckDB database."""
    output_db_path.parent.mkdir(parents=True, exist_ok=True)
    if output_db_path.exists():
        output_db_path.unlink()

    with tempfile.TemporaryDirectory() as tmp:
        data_dir = Path(tmp)
        resumes_dir = data_dir / "resumes"
        resumes_dir.mkdir(parents=True)

        # Write synthetic candidates.csv so we reuse the real extraction pipeline directly.
        candidates_csv = data_dir / "candidates.csv"
        with candidates_csv.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [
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
                ]
            )
            for cid, name, univ, prog, batch, cgpa, city, avail, _skills in SYNTHETIC_CANDIDATES:
                writer.writerow(
                    [
                        cid,
                        name,
                        univ,
                        prog,
                        batch,
                        cgpa,
                        city,
                        avail,
                        "Backend, AI",
                        f"{cid.lower()}@example.invalid",
                    ]
                )

        con = duckdb.connect(str(output_db_path))
        try:
            initialize_schema(con)
            initialize_profile_schema(con)
            initialize_shortlist_schema(con)
            initialize_inbox_schema(con)
            initialize_platform_schema(con)

            for idx, (cid, name, univ, prog, batch, cgpa, city, avail, skills) in enumerate(
                SYNTHETIC_CANDIDATES, start=1
            ):
                email = f"{cid.lower()}@example.invalid"
                # Intentionally create one CGPA discrepancy on SYN003 to showcase human review queue.
                resume_cgpa = 6.9 if cid == "SYN003" else cgpa
                resume_text = (
                    f"{name}\n"
                    f"{email} | github.com/{cid.lower()}-demo\n"
                    f"EDUCATION\n"
                    f"{prog}, {univ}, CGPA: {resume_cgpa}\n"
                    f"SKILLS\n"
                    f"{skills}\n"
                    f"PROJECTS\n"
                    f"Demo Service\n"
                    f"- Built production-style API service using {skills}.\n"
                    f"EXPERIENCE\n"
                    f"Software Intern, Synthetic Labs (2 months)\n"
                    f"- Delivered backend endpoints and automated tests using Python and Docker.\n"
                )
                raw_bytes = resume_text.encode("utf-8")
                (resumes_dir / f"{cid}.txt").write_bytes(raw_bytes)

                con.execute(
                    "INSERT INTO candidates VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        cid,
                        name,
                        univ,
                        prog,
                        batch,
                        cgpa,
                        city,
                        date.fromisoformat(avail),
                        "Backend, AI",
                        json.dumps(["Backend", "AI"]),
                        email,
                        idx,
                    ],
                )
                con.execute(
                    """
                    INSERT INTO resume_metadata VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    [
                        cid,
                        f"{cid}.txt",
                        f"resumes/{cid}.txt",
                        len(raw_bytes),
                        len(resume_text),
                        len(resume_text.strip()),
                        resume_text.count("\n") + 1,
                        sum(1 for ln in resume_text.splitlines() if ln.strip()),
                        sha256_bytes(raw_bytes),
                        True,
                        False,
                        False,
                        False,
                        1,
                        False,
                        False,
                        resume_cgpa,
                        1,
                        abs(resume_cgpa - cgpa) > 1e-6,
                        round(abs(resume_cgpa - cgpa), 4)
                        if abs(resume_cgpa - cgpa) > 1e-6
                        else None,
                        1,
                        False,
                        "[]",
                        False,
                        False,
                        "[]",
                    ],
                )
                if idx <= 3:
                    con.execute(
                        "INSERT INTO sprints VALUES (?, ?, ?, ?, ?)",
                        [
                            cid,
                            "AI Engineering",
                            72 + idx * 7,
                            f"Strong synthetic sprint delivery for {cid}.",
                            idx,
                        ],
                    )

            for req_id, fname, dtype, text in SYNTHETIC_REQUIREMENTS:
                raw_req = text.encode("utf-8")
                con.execute(
                    "INSERT INTO requirement_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        req_id,
                        fname,
                        dtype,
                        f"requirements/{fname}",
                        text,
                        len(raw_req),
                        len(text),
                        text.count("\n") + 1,
                        sha256_bytes(raw_req),
                        True,
                    ],
                )

            for idx, msg in enumerate(SYNTHETIC_INBOX, start=1):
                con.execute(
                    "INSERT INTO inbox_messages VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        msg.message_id,
                        msg.channel,
                        msg.from_type,
                        msg.from_id,
                        msg.received_at,
                        msg.subject,
                        msg.body,
                        idx,
                    ],
                )
        finally:
            con.close()

        settings = Settings(
            data_dir=data_dir,
            db_path=output_db_path,
            prompts_dir=prompts_dir,
            reports_dir=Path(tmp) / "reports",
            llm_provider_mode="mock",
            auth_mode="dev_local",
            synthetic_demo=True,
        )
        run_resume_extraction_pipeline(
            data_dir=data_dir,
            db_path=output_db_path,
            reports_dir=Path(tmp) / "reports",
            prompts_dir=prompts_dir,
            settings=settings,
        )
        ensure_dev_users_seeded(output_db_path, settings)

        sa = ShortlistAgent(db_path=output_db_path, data_dir=data_dir)
        sa.run(ShortlistRequest(requirement_id="REQ-DEMO-01"), run_id="RUN-DEMO-01")
        sa.run(ShortlistRequest(requirement_id="REQ-DEMO-02"), run_id="RUN-DEMO-02")

        ia = InboxAgent(db_path=output_db_path, prompts_dir=prompts_dir, settings=settings)
        ia.triage_batch(messages=SYNTHETIC_INBOX, persist=True)

        demo_resumes = output_db_path.parent / "resumes"
        if demo_resumes.exists():
            shutil.rmtree(demo_resumes)
        shutil.copytree(resumes_dir, demo_resumes)

    con = duckdb.connect(str(output_db_path), read_only=True)
    try:
        tables = sorted(row[0] for row in con.execute("SHOW TABLES").fetchall())
        return {t: int(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]) for t in tables}
    finally:
        con.close()


def main() -> int:
    # Respect ANTBOX_DB_PATH when set (e.g. Docker/Render builds) while defaulting safely.
    target = Settings().resolved_db_path() if os.environ.get("ANTBOX_DB_PATH") else Path("data/demo/demo.duckdb")
    counts = seed_synthetic_demo_db(target)
    print(
        json.dumps({"synthetic_demo_db": str(target), "table_counts": counts}, indent=2)
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
