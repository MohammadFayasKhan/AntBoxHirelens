"""CLI runner executing all 8 partner requirements and reporting aggregate metrics only."""

from __future__ import annotations

import json
import sys

import duckdb

from app.agents.shortlist_agent import ShortlistAgent
from app.config import Settings, resolve_data_dir
from app.database.shortlist_store import get_shortlist_table_counts
from app.models.shortlist import ShortlistRequest


def main() -> int:
    settings = Settings()
    db_path = settings.resolved_db_path()
    data_dir = resolve_data_dir(settings)
    agent = ShortlistAgent(db_path=db_path, data_dir=data_dir)

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        req_ids = [
            row[0]
            for row in con.execute(
                "SELECT requirement_id FROM requirement_documents ORDER BY requirement_id"
            ).fetchall()
        ]
        # Read dev labels ONLY after ranking to compute independent aggregate overlap.
        dev_labels: dict[str, list[str]] = {}
        for req_id, cand_id in con.execute(
            "SELECT requirement_id, candidate_id FROM dev_shortlist_labels "
            "ORDER BY requirement_id, rank"
        ).fetchall():
            dev_labels.setdefault(str(req_id), []).append(str(cand_id))
    finally:
        con.close()

    print("=== PHASE 3 SHORTLIST AGENT RUN (ALL 8 REQUIREMENTS, ZERO PII) ===")
    for req_id in req_ids:
        response, trace = agent.run(
            ShortlistRequest(requirement_id=req_id),
            run_id=f"PHASE3-{req_id}",
        )
        req = response.normalized_requirement
        if response.status == "clarification_required":
            print(
                f"{req_id} | status={response.status} | unresolved={response.unresolved_rule} | "
                f"question={response.clarifying_question!r} | tokens={trace.total_tokens} | "
                f"cost=${trace.estimated_cost_usd:.4f} | latency={trace.total_latency_ms:.2f}ms"
            )
            continue

        top_ids = [c.candidate_id for c in response.shortlist]
        overlap_str = "held-out"
        if req_id in dev_labels:
            gold = set(dev_labels[req_id])
            overlap = len(gold & set(top_ids))
            overlap_str = f"{overlap}/{len(gold)}"

        verified_citations = sum(
            1 for c in response.shortlist for r in c.reasons for cit in r.citations if cit.verified
        )
        total_citations = sum(
            1 for c in response.shortlist for r in c.reasons for _ in r.citations
        )
        must = req.must_have_skills if req else []
        print(
            f"{req_id} | status={response.status} | must={must} | "
            f"considered={response.candidates_considered} eligible={response.candidates_eligible} "
            f"review_excl={response.candidates_requiring_review} shortlisted={len(top_ids)} | "
            f"citations={verified_citations}/{total_citations} | dev_overlap={overlap_str} | "
            f"tokens={trace.total_tokens} cost=${trace.estimated_cost_usd:.4f} "
            f"latency={trace.total_latency_ms:.2f}ms"
        )

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        print("Phase 3 DuckDB rows:", get_shortlist_table_counts(con))
        # Print 2 sample PII-free execution trace summaries (1 completed, 1 clarification).
        for sample_id in ("PHASE3-REQ-01", "PHASE3-REQ-04"):
            row = con.execute(
                """
                SELECT run_id, requirement_id, status, candidates_considered,
                       candidates_eligible, candidates_excluded_review,
                       candidates_shortlisted, provider_name, model_name,
                       total_tokens, estimated_cost_usd, total_latency_ms,
                       tools_called_json
                FROM execution_traces
                WHERE run_id = ?
                """,
                [sample_id],
            ).fetchone()
            if row:
                print(
                    f"Trace[{sample_id}]:",
                    json.dumps(
                        {
                            "run_id": row[0],
                            "requirement_id": row[1],
                            "status": row[2],
                            "considered": row[3],
                            "eligible": row[4],
                            "review_excluded": row[5],
                            "shortlisted": row[6],
                            "provider": row[7],
                            "model": row[8],
                            "total_tokens": row[9],
                            "cost_usd": row[10],
                            "latency_ms": row[11],
                            "tools_called": json.loads(row[12]),
                        }
                    ),
                )
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
