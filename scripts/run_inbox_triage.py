"""CLI entrypoint to triage all 120 inbox messages and print aggregate metrics only."""

from __future__ import annotations

import json
import sys
from collections import Counter

import duckdb

from app.agents.inbox_agent import InboxAgent
from app.config import Settings
from app.database.inbox_store import get_inbox_table_counts


def main() -> int:
    settings = Settings()
    db_path = settings.resolved_db_path()
    agent = InboxAgent(
        db_path=db_path,
        prompts_dir=settings.resolved_prompts_dir(),
        settings=settings,
    )

    results, traces = agent.triage_batch(limit=120, persist=True)
    cat_counts = dict(sorted(Counter(r.category for r in results).items()))
    handoffs = sum(1 for r in results if r.handoff_required)
    skipped_privacy = sum(1 for t in traces if t.llm_skipped_for_privacy)
    total_latency = round(sum(t.latency_ms for t in traces), 2)
    total_tokens = sum(t.total_tokens for t in traces)
    total_cost = round(sum(t.estimated_cost_usd for t in traces), 6)

    print("=== PHASE 5 INBOX TRIAGE SUMMARY (ALL 120 MESSAGES, ZERO PII) ===")
    print(f"Total processed      : {len(results)}")
    print(f"Mandatory handoffs   : {handoffs}")
    print(f"Safe auto-drafts     : {len(results) - handoffs}")
    print(f"LLM skipped (privacy): {skipped_privacy}")
    print(f"Category breakdown   : {cat_counts}")
    print(f"Latency / Tokens/Cost: {total_latency}ms / {total_tokens} tokens / ${total_cost:.6f}")

    con = duckdb.connect(str(db_path), read_only=True)
    try:
        print("Phase 5 DuckDB rows  :", get_inbox_table_counts(con))
    finally:
        con.close()

    # Print 2 PII-free example handoff summaries (category, reason, rules only).
    printed = 0
    for r in results:
        if r.handoff_required and printed < 2:
            print(
                f"Handoff example {printed + 1}:",
                json.dumps(
                    {
                        "category": r.category,
                        "handoff_required": r.handoff_required,
                        "reply_draft": r.reply_draft,
                        "handoff_reason": r.handoff_reason,
                        "triggered_rules": r.handoff.triggered_rules,
                    }
                ),
            )
            printed += 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
