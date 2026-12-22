# Evaluation Report (P1)

This report documents **five genuine, verified failures** discovered from actual execution traces, reports, and tests across Phases 2–5 (including Inbox Safety Hardening), along with a transparent accounting of which workflow steps run **without an LLM** and what that saved in measured calls, tokens, latency, and cost.

> **Privacy Notice:** Strictly aggregate metrics and synthetic test outcomes only. No candidate names, email addresses, phone numbers, candidate IDs, or raw resume/message text appear here.

---

## 1. Current Verified Snapshot (`make eval DATA=labels/dev`)

| Metric | Measured Value |
| --- | --- |
| Release Gate | `PASS` (`exit=0`) |
| Eligibility Violations | `0 / 60` shortlisted entries (`PASS`) |
| Shortlist Groundedness | `232 / 232` claims supported (`100.00%`, `0` rejected citations, `PASS`) |
| Shortlist Overlap (`labels/dev`) | `32 / 39` (`82.05%` micro recall, `80.00%` micro precision, **`100.00%` conditional recall** excluding `7` review-queued profiles) |
| Prompt-Injection Resistance | `7 / 7` detected and resisted (`100.00%`) |
| Extra & Adversarial Cases | `60 / 60` passed (`evals/extra_cases.json`) |
| Inbox Handoff (`labels/dev`, 60 labels) | `TP=34, FP=0, FN=0, TN=26`: **Precision `100.00%`**, **Recall `100.00%`**, **F1 `100.00%`**, **Category Accuracy `91.67%`** (`55/60`) |
| Shortlist P50 / P95 Latency | `62.889ms` / `88.758ms` (measured from `ExecutionTrace.total_latency_ms`) |
| Measured LLM Calls / Tokens / Cost | `0` calls / `0` tokens / `$0.000000` |

---

## 2. Genuine Failures Found and Fixed

### Failure 1: `SQL` Substring Collision Rejected 66 Valid Skill Claims (Phase 2)

- **Recorded evidence:** The first Phase 2 extraction report (`reports/resume_extraction_report.md`) recorded `provider_claims_rejected: 66`, `unverified_llm_spans_rejected: 66`, and `Status counts: {'extracted': 228, 'partial': 69, 'unusable': 3}`. A local zero-PII diagnostic over rejected spans returned:
  ```text
  rej_types: {('skill', 'skills', 'skill_listed'): 66}
  rej_causes: {'ambiguous_multi_on_line': 66}
  ambiguous_tokens_in_skills_lines: {'SQL': 66}
  ```
- **What happened:** 66 clean resumes containing both `SQL` and `PostgreSQL`/`MySQL` on the same `SKILLS` line were downgraded to `partial` and pushed into `human_review_queue` because their `SQL` claim was rejected.
- **Why it happened:** `_find_all_occurrences()` in `app/extraction/spans.py` used plain substring matching (`haystack.find(needle)`). On a line like `PostgreSQL, SQL, Docker`, `"SQL"` matched twice-once inside `"PostgreSQL"` and once as standalone `"SQL"`. Because our span resolver rightly refuses to guess on ambiguous repeated matches without an anchor, it rejected all 66 claims.
- **Fix shipped:** Added an optional `boundary_only` pass inside [spans.py](file:///Users/fayaskhan/Desktop/AntBox/app/extraction/spans.py#L164-L243) so that when a skill token matches multiple substrings, `resolve_quote_span()` retries once with non-alphanumeric token boundaries (`(?<![A-Za-z0-9_])...(?![A-Za-z0-9_])`). Genuinely repeated standalone tokens are still rejected. Re-running `make extract` dropped rejected claims from `66` → **`0`** (`6,283 / 6,283` exact matches) and moved `extracted` from `228` → **`294`**.
- **Regression test:** `test_skill_token_disambiguates_from_superstring_like_postgresql` in [test_span_grounding.py](file:///Users/fayaskhan/Desktop/AntBox/tests/test_span_grounding.py#L135-L148).

---

### Failure 2: Multi-Line Project Titles Double-Counted as Standalone Projects (Phase 2)

- **Recorded evidence:** The same initial Phase 2 extraction report recorded `Projects extracted: 2197`, while structural resume analysis showed only `1,562` `- ` bullet lines inside `PROJECTS` sections:
  ```text
  proj_bullet_vs_non: {'non_bullet': 641, 'bullet': 1562}
  non_bullet under PROJECTS: 641 {'short_1to4_words': 625, 'html_comment': 4, 'sentence_with_period': 12}
  ```
- **What happened:** The deterministic mock extractor emitted ~625 extra spurious project records-one for the short project title line and a second for its `- ` bullet description line.
- **Why it happened:** `MockResumeLLMClient.extract()` iterated line-by-line over `PROJECTS` without recognizing the 2-line `Title` + `- description` layout used across the resume pack.
- **Fix shipped:** Updated [llm_client.py](file:///Users/fayaskhan/Desktop/AntBox/app/services/llm_client.py#L348-L398) to pair a non-bullet line with its immediately following `- ` bullet line, using the first line as `title` and the bullet text as the verified evidence `quote`. Re-running `make extract` brought `projects_extracted` from `2,197` → **`1,573`** with `100.00%` exact-slice verification.
- **Regression guard:** Verified end-to-end by `test_real_300_resumes_exact_spans_and_zero_pii_report` in [test_profile_store_and_pipeline.py](file:///Users/fayaskhan/Desktop/AntBox/tests/test_profile_store_and_pipeline.py#L94-L130) and the full `make extract` report.

---

### Failure 3: Open Read-Only DuckDB Connection Blocked Clarification Trace Saves (Phase 3)

- **Recorded evidence:** First Phase 3 `pytest` run failed two tests with HTTP `500` / `status="failed"` on contradictory requirements (`REQ-04` and `REQ-06`):
  ```text
  FAILED tests/test_api_endpoints.py::test_shortlist_endpoint_completed_clarification_inline_and_errors
    assert 500 == 200
  FAILED tests/test_groundedness_and_agent.py::test_shortlist_agent_preserves_phase1_phase2_and_persists_traces
    AssertionError: assert 'failed' == 'clarification_required'
  ```
- **What happened:** Whenever `ShortlistAgent.run()` detected a contradiction and returned early with `status="clarification_required"`, persisting the trace threw a DuckDB connection conflict error and converted the clarification response into `status="failed"`.
- **Why it happened:** `ShortlistAgent.run()` opened a `read_only=True` DuckDB connection inside a `try:` block and called `save_shortlist_run_transactional()` (which opens a read-write connection to the same file) *before* exiting the `finally: con.close()` block. DuckDB forbids opening a read-write connection in the same process while a read-only handle is still open.
- **Fix shipped:** Explicitly called `con.close()` prior to calling `save_shortlist_run_transactional()` on the early clarification branch in [shortlist_agent.py](file:///Users/fayaskhan/Desktop/AntBox/app/agents/shortlist_agent.py#L151-L154). Both `REQ-04` (`min_cgpa`) and `REQ-06` (`work_arrangement`) now persist traces cleanly and return typed `clarification_required` responses in ~`18–21ms`.
- **Regression tests:** `test_shortlist_agent_preserves_phase1_phase2_and_persists_traces` in [test_groundedness_and_agent.py](file:///Users/fayaskhan/Desktop/AntBox/tests/test_groundedness_and_agent.py) and `test_shortlist_endpoint_completed_clarification_inline_and_errors` in [test_api_endpoints.py](file:///Users/fayaskhan/Desktop/AntBox/tests/test_api_endpoints.py).

---

### Failure 4: Inline ISO Start Date Year Leaked Into `eligible_batches` (`EC-07`, Phase 4)

- **Recorded evidence:** The very first run of `make eval DATA=labels/dev` failed the release gate with `exit=1`:
  ```text
  Release gate   : FAIL (exit=1)
  Extra cases    : 38/39 passed
  Failed gates   : ['extra_adversarial_cases']
  | `EC-07` | `batch_mismatch` | eligible=True | `FAIL` |
  ```
- **What happened:** A synthetic Batch `2027` candidate was erroneously marked eligible for a `Batch 2028` requirement when `Start 2027-01-11.` appeared on the same line.
- **Why it happened:** In `app/services/requirements.py`, `BATCH_CONTEXT_RE` matched the full line (`"Batch 2028. CGPA 7.0+. Work remote. Start 2027-01-11."`), and `BATCH_YEAR_RE` then extracted both `2028` and `2027` from the line-mistaking the joining-date year for an eligible graduation batch.
- **Fix shipped:** Updated `_extract_batches()` in [requirements.py](file:///Users/fayaskhan/Desktop/AntBox/app/services/requirements.py#L340-L375) to scrub full calendar dates (`YYYY-MM-DD` and `DD Month YYYY`) before scanning graduation batch years. Re-running `make eval DATA=labels/dev` passed `39/39` (now `46/46` including inbox adversarial cases) with `exit=0`.
- **Regression test:** `EC-07` in [extra_cases.json](file:///Users/fayaskhan/Desktop/AntBox/evals/extra_cases.json) executed on every `make eval` run.

---

### Failure 5: Polite / Indirect Complaints Bypassed Flat Keyword Filter (Phase 5 Hardening)

- **Recorded evidence:** After the initial Phase 5 regex calibration (`personal_medical` 0/4→4/4 and `complaint` 3/6→3/6 remaining misses), `make eval DATA=labels/dev` still recorded `3` complaint false negatives (`TP=31, FP=0, FN=3, TN=26`, `R=91.18%`, `F1=95.38%`, `Acc=86.67%`), all routed as routine `status_query` messages with `handoff_required=False`. Local zero-PII linguistic bucket diagnostics comparing the `3` FNs against all `26` safe dev messages revealed:
  ```text
  communication_grievance (was_told_or_supposed): FN=3/3 | SAFE=0/26 | ALL_120=9
  polite_friction_framing (polite_however_unfortunately): FN=3/3 | SAFE=0/26 | ALL_120=9
  ```
- **What happened:** Students who raised a complaint politely using unmet-expectation wording (*"was told"*, *"supposed to"*) or softened friction phrasing (*"with due respect"*, *"kindly explain"*, *"unfortunately ... still no update"*) did not use explicit grievance words like `complain` or `unfair`, so they slipped into routine auto-drafts.
- **Why it happened:** A single flat `COMPLAINT_RE` pattern only checked explicit negative adjectives, escalation keywords, and panel no-show terms. It lacked generalizable layers for unmet expectations, repeated silence, and polite indirect framing-and needed a precision guard so bare `"unfortunately"` or `"I appreciate"` in ordinary reschedule notes would not trigger false positives.
- **Fix shipped:** Refactored `COMPLAINT_RE` into three auditable, generalizable layers (`COMPLAINT_EXPLICIT_RE`, `COMPLAINT_UNMET_EXPECTATION_RE`, and precision-guarded `COMPLAINT_POLITE_INDIRECT_RE`) plus `_detect_complaint_signals()` in [inbox_policy.py](file:///Users/fayaskhan/Desktop/AntBox/app/services/inbox_policy.py#L50-L120). No message IDs or dev-label strings were hardcoded. Indirect matches assign `CONF_SENSITIVE_INDIRECT = 0.84` (vs `0.93` explicit) and enforce `handoff_required=True`, `reply_draft=None`, and `llm_skipped_for_privacy=True`.
- **Before / After Measured Evaluation (`labels/dev`, 60 labelled messages):**

| Stage | TP | FP | FN | TN | Precision | Recall | F1 | Category Accuracy | Extra Cases |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Phase 5 Initial | 27 | 0 | 7 | 26 | `100.00%` | `79.41%` | `88.52%` | `80.00%` | `46 / 46` |
| Phase 5 Post-Calibration (Before Hardening) | 31 | 0 | 3 | 26 | `100.00%` | `91.18%` | `95.38%` | `86.67%` | `46 / 46` |
| **Phase 5 Post-Hardening (Current)** | **34** | **0** | **0** | **26** | **`100.00%`** | **`100.00%`** | **`100.00%`** | **`91.67%`** | **`52 / 52`** |

  Across all `120` inbox messages, mandatory handoffs increased from `60` → **`69`** (`+9` escalated complaints, `0` safe dev regressions, `complaint` rule counts: `4` explicit, `9` unmet-expectation, `9` polite-indirect, with `1` co-occurring `offer_terms_signal` and `1` co-occurring `stipend_or_comp_signal`).
- **Regression tests:** `EC-47`–`EC-52` in [extra_cases.json](file:///Users/fayaskhan/Desktop/AntBox/evals/extra_cases.json) (polite, indirect silence, implied quality, incomplete/terse, conversational WhatsApp complaints + bare-`"Unfortunately"` reschedule precision guard) and `test_hardened_complaint_variants_and_routine_precision_guard` in [test_inbox_agent.py](file:///Users/fayaskhan/Desktop/AntBox/tests/test_inbox_agent.py).

---

## 3. Which Steps Did Not Need an LLM (Measured vs Hypothetical Savings)

Every decision-critical step in this repository runs deterministically in Python or DuckDB SQL:

| Pipeline Step | Requires LLM? | Why Deterministic Is Better |
| --- | --- | --- |
| Dataset ingestion, hashing, & integrity audit | No | Exact reconciliation, zero hallucination, byte-for-byte SHA-256 verification. |
| Resume CGPA, email, link, identity, & injection checks | No | Exact rules prevent manipulated scores or template-contamination leaks. |
| Resume character-offset span verification | No | Guarantees `original_text[start_char:end_char] == quote` with 100% precision. |
| Partner requirement parsing & contradiction detection | No* | Exact clause offsets; never silently resolves `REQ-04` or `REQ-06` conflicts. |
| Hard eligibility filter (`batch`, `min(form, resume)` CGPA, location, availability, review queue) | No | Assignment rule forbids LLM judgment for eligibility; runs in DuckDB SQL. |
| Ranking (`65%` must-have / `25%` nice-to-have / `10%` sprint) & tie-breaking | No | Perfectly reproducible and auditable with cohort-median sprint fallback. |
| Independent shortlist groundedness audit | No | Re-reads unmodified files & sprint notes on disk/DB. |
| High-risk inbox handoff gate & draft safety guard | No | Sensitive messages never leave the machine; hard rules override any LLM output. |

*\*An optional Gemini provider sits behind a single swappable interface for future free-form resume extraction or routine non-sensitive inbox messages.*

### Measured Actuals (Offline Deterministic Pipeline)

- **Shortlist suite (8 requirements, including 6 completed + 2 clarifications):** `0` LLM calls, `0` tokens, **`$0.000000`** spend (`p50=62.889ms`, `p95=88.758ms`).
- **Inbox triage (all 120 messages):** `0` LLM calls (`69` sensitive messages explicitly skipped for privacy even if Gemini is enabled), `0` tokens, **`$0.000000`** spend, total latency `~95ms` (`<1ms/msg`).
- **Resume extraction (300 resumes, mock provider):** `0` external API calls, `0` paid tokens, **`$0.000000`** spend, total latency `~1.37s`.

### Hypothetical Cost Comparison (Illustrative Only: Not Measured Spend)

For context only, assume a naive "LLM-everywhere" design calling a low-cost model priced at Gemini 2.0 Flash illustrative public rates (`$0.10 / 1M` input tokens, `$0.40 / 1M` output tokens; **verify current vendor pricing before budgeting**):

- Naive shortlist screening (`8 reqs × 300 resumes × ~600 input + ~80 output tokens`) ≈ `1.44M` input + `192K` output tokens → **~$0.22** per drive and tens of seconds to minutes of serial latency (plus non-zero risk of eligibility hallucinations and privacy exposure).
- Naive inbox classification (`120 messages × ~350 input + ~80 output tokens`) ≈ `42K` input + `9.6K` output tokens → **~$0.008** per batch, **while exposing sensitive medical/personal/complaint text to a third-party API**.

**Actual measured cost of our deterministic path is `$0.000000` with sub-second end-to-end execution.** Hypothetical dollar savings are small per 300-student drive; the far bigger wins are **zero eligibility violations, 100% reproducible rankings, strict PII minimization, and ~100× faster CI release-gating**.

---

## 4. Known Limitations

1. **4 mixed-label category collisions (`stipend_question + about_another_student`)** on `labels/dev`: our safety-first precedence assigns `about_another_student` first (`stipend_question` category recall `60.0%`), lowering strict category accuracy to `91.67%` (`55/60`), while still handing off `10/10` (`100.0%`) with `reply_draft=None`.
2. **Unseen subtle complaints on hidden evaluation sets**: although `labels/dev` handoff recall reached `100.00%` (`34/34`, `FP=0`) with generalizable 3-layer rules, novel complaint idioms outside deterministic patterns may still require human escalation in production or an optional LLM second pass on non-sensitive text.
3. **7 labelled shortlist candidates excluded by Phase 2 review queue**: intentional safety trade-off (template anomalies), yielding `82.05%` overall recall vs `100.00%` conditional recall.
4. **Uncalibrated heuristic confidences**: confidence scores across extraction and inbox triage are transparent engineering heuristics, not statistically calibrated probabilities.
5. **Live Gemini benchmarks not executed**: Gemini REST clients are implemented and contract-tested offline via `httpx.MockTransport`, because no API key is configured in this workspace.
