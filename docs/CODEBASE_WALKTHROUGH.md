# Codebase Walkthrough (Per-Module Reference)

| Module | What It Does | Why It Exists | Key Functions / Classes | How to Modify |
| --- | --- | --- | --- | --- |
| `app/config.py` | Loads env vars & relative paths | Keeps config swappable without hardcoded paths | `Settings`, `resolve_data_dir()` | Add fields with `AliasChoices` and update `.env.example` |
| `app/ingestion/` | Parses, validates, audits data pack | Reconciles all 313 pack files cleanly before extraction | `parsers.py`, `validators.py`, `pipeline.py` | Extend anomaly checks in `validators.py` + `tests/test_anomaly_detectors.py` |
| `app/extraction/spans.py` | Line indexer & exact slice verifier | Guarantees `original_text[start:end] == quote` | `parse_resume_sections()`, `resolve_quote_span()` | Add section aliases carefully and keep boundary tests green |
| `app/services/llm/router.py` | Async Gemini/Groq/Mock router | One interface with retry, failover, telemetry, truthful fallback | `LLMRouter`, `generate_structured()` | Add new providers implementing `BaseAsyncLLMProvider` |
| `app/services/llm/gemini_provider.py` | `google-genai` async adapter | Official SDK structured output + token counts | `GeminiAsyncProvider`, `classify_gemini_error()` | Update schema cleaning if Google adds new fields |
| `app/services/llm/groq_provider.py` | `AsyncGroq` async adapter | Capability-aware JSON mode + Pydantic validation | `GroqAsyncProvider`, `groq_supports_strict_json_schema()` | Add newly verified models to `GROQ_STRICT_JSON_SCHEMA_MODELS` |
| `app/services/requirements.py` | Parses partner docs & contradictions | Never guesses `REQ-04`/`REQ-06` conflicts | `parse_requirement_document()` | Add date/skill regexes cautiously and verify `EC-07` |
| `app/services/eligibility.py` | Hard SQL/code eligibility filter | Enforces brief rule: no LLM control over eligibility | `evaluate_hard_eligibility()`, `EligibilityConfig` | Keep batch, lower-CGPA, location, availability, review checks deterministic |
| `app/services/ranking.py` | 65/25/10 demonstrated ranker | Auditable scoring with cohort-median sprint fallback | `rank_eligible_candidates()`, `RankingConfig` | Tune weights in `RankingConfig` (never hardcode IDs) |
| `app/services/groundedness.py` | Independent citation auditor | Blocks hallucinated/shifted/skills-only citations | `validate_shortlist_groundedness()` | Always re-read unmodified source files |
| `app/services/inbox_policy.py` | 3-layer complaint & handoff policy | Keeps sensitive messages off LLMs & blocks unsafe drafts | `run_deterministic_triage()`, `_detect_complaint_signals()`, `validate_reply_safety()` | Add generalizable patterns + regression cases in `extra_cases.json` |
| `app/services/auth.py` | `scrypt` + HMAC DB sessions + RBAC | Protects candidate data in production mode | `hash_password()`, `authenticate_user()`, `get_current_user()` | Adjust role tuples in `app/api/v1_routes.py` |
| `app/services/observability.py` | JSON logs, correlation IDs, rate limit | Safe operational visibility with secret redaction | `ObservabilityAndSecurityMiddleware`, `SlidingWindowRateLimiter` | Adjust `rate_limit_per_minute` via env |
| `app/database/platform_store.py` | 7 additive platform DuckDB tables | Preserves all 26 original Phase 1–5 tables untouched | `initialize_platform_schema()`, `append_audit_log()` | Keep `human_review_decisions` append-only |
| `app/api/v1_routes.py` | Versioned `/api/v1/*` REST API | Powers all 8 React SaaS pages cleanly | `build_v1_router()` | Add typed Pydantic schemas in `app/models/platform.py` |
| `evals/` | Release-gating evaluator (`exit 0/1/2`) | Prevents safety regressions on dev/hidden labels | `runner.py`, `metrics.py`, `extra_cases_runner.py` | Add new cases to `evals/extra_cases.json` |
| `frontend/src/` | React 18 + TS + Tailwind SaaS UI | Full operational workspace across 8 pages | `AppShell.tsx`, `api/client.ts`, `pages/*.tsx` | Mirror backend response types in `src/api/types.ts` |
| `scripts/seed_synthetic_demo.py` | 100% synthetic demo DB generator | Safe public/Docker demo without real student data | `seed_synthetic_demo_db()` | Keep all records prefixed `SYN` |
