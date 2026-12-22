# Architecture Decision Log

| # | Decision | Rationale | Alternative Rejected |
| --- | --- | --- | --- |
| ADR-01 | DuckDB for candidate analytics & local platform store | Matches assignment brief, zero external DB setup, fast SQL hard filtering | Requiring PostgreSQL server for local single-user sprint |
| ADR-02 | Byte-for-byte unmodified source files | Guarantees `original_text[start_char:end_char] == quote` with zero drift | Normalizing text before offset calculation |
| ADR-03 | Effective CGPA = `min(form, resume)` | Follows `labels/dev/README.md` conservative rule while preserving both values | Taking max or silently preferring resume |
| ADR-04 | 65/25/10 demonstrated-evidence ranking + cohort-median sprint | Transparent configurable weights; skills-only entries get 0 credit; no penalty for missing sprints | Black-box LLM ranking or scoring missing sprints as 0 |
| ADR-05 | Keep `human_review_queue` exclusion strict | Brief forbids silently shortlisting flagged profiles even if dev overlap drops (`82.05%` vs `100.00%` cond. recall) | Weakening safety filters to chase dev overlap |
| ADR-06 | Official `google-genai` + `groq` SDKs in `app/services/llm/` | Typed async calls, exact token metadata, capability-aware JSON mode, explicit error classification | Maintaining ad-hoc raw REST wrappers or LangChain bloat |
| ADR-07 | Default Groq model `openai/gpt-oss-120b` | Verified accessible via live `models.list()` and supports strict `json_schema` | Hardcoding `llama-3.3-70b-versatile` (404 on workspace key) |
| ADR-08 | 3-layer complaint detector with clause precision guards | Caught all 3 polite/indirect dev FNs (`R: 91.18% -> 100.00%`) with `FP=0` | Hardcoding message IDs or naive bare-word `"unfortunately"` rule |
| ADR-09 | Stdlib `scrypt` + DB-backed HMAC bearer sessions | Zero extra binary deps, random per-user salt, instant logout revocation | Hardcoded static API tokens or plaintext passwords |
| ADR-10 | Append-only `human_review_decisions` & `inbox_draft_edits` | Preserves immutable provenance of registration data, resumes, and reviewer rationale | Overwriting `candidates.cgpa` in place |
