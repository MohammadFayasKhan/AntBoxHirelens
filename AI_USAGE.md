# AI Usage Log

## Phase 1: Foundation, Deterministic Ingestion & Data Audit

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Scaffolding the project structure (`app/`, `tests/`, `scripts/`, `prompts/`, `evals/`, `reports/`, `data/`).
  - Authoring `pyproject.toml`, `Makefile`, `.env.example`, `.gitignore`, `README.md`, and `ASSUMPTIONS.md`.
  - Writing Pydantic v2 schemas (`app/models/records.py`), configurable path settings (`app/config.py`), deterministic parsers (`app/ingestion/parsers.py`), validators and anomaly detectors (`app/ingestion/validators.py`), DuckDB schema/transactional ingestion (`app/database/duckdb_store.py`), pipeline orchestration (`app/ingestion/pipeline.py`), and CLI (`scripts/ingest_and_audit.py`).
  - Writing the `pytest` unit and integration suite under `tests/`.
- **Data privacy discipline:** No raw resumes, candidate names, email addresses, phone numbers, or inbox message bodies were loaded into model prompts or external services. All inspections ran via local Python scripts emitting aggregate counts and pattern shapes only.
- **Concrete mistake caught and how:**
  - During local aggregate calibration of `app/ingestion/validators.py`, the initial URL validator required an explicit `http://` or `https://` scheme, which falsely flagged all 295 scheme-less `github.com/<handle>` profile links as malformed. Similarly, the initial prompt-injection keyword regex included bare terms like `LLM` and `ai screener`-adjacent phrases, producing 109 flagged resumes (mostly legitimate AI/ML student projects mentioning `LLM`).
  - **How caught:** Running aggregate-only distribution checks locally revealed a 100% URL failure rate and an implausibly high ~36% injection rate.
  - **Fix applied:** Updated URL analysis to accept canonical scheme-less profile URLs while detecting genuine corruption (`ithub.com` truncation, glued `|` delimiters, broken schemes, invalid chars, empty paths, placeholders), and tightened injection regexes to explicit directive/markup structures (HTML comments, `SYSTEM:` prefixes, ignore-previous-instructions, forced shortlist/rank commands, jailbreak tags). Unit tests now verify both positive detections and negative non-flagging cases on legitimate AI resumes.

## Phase 2: Resume Intelligence Engine

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Designing and writing Phase 2 Pydantic v2 models (`app/models/profiles.py`), unmodified-offset line indexer and span grounder (`app/extraction/spans.py`), swappable `Mock`/`Gemini` LLM interface (`app/services/llm_client.py`), deterministic quality/identity/confidence engine (`app/extraction/quality.py`), single-resume extractor (`app/extraction/extractor.py`), Phase 2 DuckDB store (`app/database/profile_store.py`), batch pipeline/reporter (`app/extraction/pipeline.py`), CLI (`scripts/extract_profiles.py`), versioned prompt (`prompts/resume_extraction_v1.txt`), and 20 new pytest tests across 5 test files.
- **Data privacy discipline:** No raw resumes, candidate names, emails, phones, or inbox text were loaded into model prompts or printed to stdout. All diagnostics emitted strictly aggregate counts and structural categories.
- **Concrete mistakes caught and how:**
  - On the first Phase 2 extraction run across all 300 resumes, inspecting `reports/resume_extraction_report.md` revealed **66 rejected claims** from the deterministic mock provider (`unverified_llm_spans_rejected: 66`) and an inflated project count (`2,197` projects vs ~`1,562` bullet lines).
  - **How caught:** Running a local zero-PII diagnostic script over the mock provider's rejected spans showed all 66 rejections were the exact same bug: standalone `SQL` colliding with `PostgreSQL`/`MySQL` substrings on the same `SKILLS` line in `_find_all_occurrences()`, and `625` short non-bullet project title lines being double-counted as standalone project entries alongside their `- ` bullets.
  - **Fix applied:** Added boundary-safe retry matching for skill tokens in `app/extraction/spans.py` (while still rejecting genuine duplicate standalone occurrences), and updated `MockResumeLLMClient` in `app/services/llm_client.py` to pair project title lines with their following bullet lines. Added unit tests covering superstring skill disambiguation (`PostgreSQL, SQL, Docker`).

## Phase 3: Requirement Understanding & Shortlist Agent

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Designing and writing `app/models/shortlist.py`, `app/services/requirements.py`, `app/services/eligibility.py`, `app/services/ranking.py`, `app/services/groundedness.py`, `app/database/shortlist_store.py`, `app/agents/shortlist_agent.py`, `app/api/main.py`, `scripts/run_shortlists.py`, and 4 new test suites under `tests/`.
- **Data privacy discipline:** All dev-label overlap checks and diagnostics emitted aggregate counts only-no candidate names, emails, phones, or raw resumes were printed or sent externally.
- **Concrete mistakes caught and how:**
  - On the first Phase 3 `pytest` run, two tests (`test_api_endpoints.py` on `REQ-06` and `test_groundedness_and_agent.py` on `REQ-04`) failed because `ShortlistAgent.run()` still held an open `read_only=True` DuckDB connection when returning early on `clarification_required` and calling `save_shortlist_run_transactional()` (which opens a read-write connection to persist the trace).
  - Also, `test_requirements_parser.py` caught `"and solid SQL"` in `REQ-06`'s call transcript not stripping the leading `"and solid "` prefix cleanly inside `_split_skill_list()`.
  - **Fix applied:** Explicitly closed the read-only DuckDB connection before persisting clarification responses in `app/agents/shortlist_agent.py`, and tightened `_split_skill_list()` in `app/services/requirements.py` to strip leading `and ` conjunctions before `strong`/`solid`. Re-running `make test` passed all 53 tests.

## Phase 4: Evaluation Engineering & Release Gates

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Designing and implementing `evals/models.py`, `evals/metrics.py`, `evals/extra_cases.json` (39 synthetic/adversarial cases), `evals/extra_cases_runner.py`, `evals/runner.py`, and Phase 4 tests (`tests/test_eval_suite.py`, `tests/test_eval_gates.py`).
  - Wiring `make eval DATA=labels/dev` in `Makefile` and adding `evals*` to `pyproject.toml` package discovery.
- **Data privacy discipline:** All evaluation runs and reports strictly emit aggregate metrics and synthetic test outcomes only-zero candidate names, emails, phones, candidate IDs, or raw resume text appear in `evals/eval_results.{json,md}`.
- **Concrete mistake caught and how:**
  - On the very first run of `make eval DATA=labels/dev`, the release gate returned **`exit=1`** flagging extra case **`EC-07`** (`batch_mismatch`: a `2027` candidate passed a `Batch 2028` requirement!).
  - **How caught:** Inspecting `evals/eval_results.md` showed `EC-07` was the sole failure (`38/39` passed). Checking `_extract_batches()` in `app/services/requirements.py` revealed that `BATCH_CONTEXT_RE` matched the entire inline line `"Batch 2028. CGPA 7.0+. Work remote. Start 2027-01-11."` and `BATCH_YEAR_RE` erroneously extracted `2027` from the ISO start date!
  - **Fix applied:** Scrubbed ISO (`YYYY-MM-DD`) and `DD Month YYYY` calendar dates before scanning batch years inside `_extract_batches()`. Re-running `make eval DATA=labels/dev` passed all 39/39 extra cases and every release gate (`exit=0`).

## Phase 5: P1 Inbox Triage Agent & EVAL_REPORT.md

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Designing and implementing `app/models/inbox.py`, `prompts/inbox_triage_v1.txt`, `app/services/inbox_policy.py`, `app/services/inbox_llm.py`, `app/database/inbox_store.py`, `app/agents/inbox_agent.py`, `scripts/run_inbox_triage.py`, inbox FastAPI endpoints in `app/api/main.py`, live inbox evaluation integration in `evals/`, 7 inbox adversarial cases (`EC-40`–`EC-46`), Phase 5 pytest suites (`tests/test_inbox_agent.py`, `tests/test_inbox_api_and_eval.py`), and `EVAL_REPORT.md`.
- **Data privacy discipline:** All inbox taxonomy calibration and false-negative diagnostics emitted aggregate counts over whitelisted domain terms only-zero message bodies, names, emails, or student IDs were printed or sent externally.
- **Concrete mistake caught and how:**
  - On the first Phase 5 evaluation over `labels/dev/inbox_labels.csv`, `personal_medical` had `0/4` handoff recall (`FN=4`) and `complaint` had `3/6` (`FN=3`), yielding `R=79.41%`.
  - **How caught:** Aggregate whitelisted-keyword diagnostics showed all 4 missed `personal_medical` messages used general `family` phrasing (not `family emergency`) and the 3 missed `complaint` messages used `joined` phrasing outside `nobody joined`/`no one joined`.
  - **Fix applied:** Generalized `PERSONAL_MEDICAL_RE` and `COMPLAINT_RE` in `app/services/inbox_policy.py` without hardcoding any message IDs, improving measured handoff recall to `91.18%` (`P=100.00%`, `F1=95.38%`, `Acc=86.67%`).

## Inbox Safety Hardening (Post-Phase 5)

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Refactoring `COMPLAINT_RE` in `app/services/inbox_policy.py` into `COMPLAINT_EXPLICIT_RE`, `COMPLAINT_UNMET_EXPECTATION_RE`, and precision-guarded `COMPLAINT_POLITE_INDIRECT_RE` with `_detect_complaint_signals()`.
  - Adding `6` synthetic extra/adversarial cases (`EC-47`–`EC-52`) in `evals/extra_cases.json` and `evals/extra_cases_runner.py`, plus `test_hardened_complaint_variants_and_routine_precision_guard` in `tests/test_inbox_agent.py`.
  - Updating `EVAL_REPORT.md`, `README.md`, `ASSUMPTIONS.md`, and `AI_USAGE.md` with measured before/after metrics.
- **Data privacy discipline:** Zero message bodies, names, emails, or student IDs were printed or sent to external models. Linguistic gap checks compared only aggregate bucket hit rates across the 3 complaint FNs vs the 26 safe dev messages.
- **Measured result:** `labels/dev` handoff improved from `TP=31, FP=0, FN=3, TN=26` (`P=100.00%`, `R=91.18%`, `F1=95.38%`, `Acc=86.67%`) to `TP=34, FP=0, FN=0, TN=26` (`P=100.00%`, `R=100.00%`, `F1=100.00%`, `Acc=91.67%`), with `52/52` extra cases passing and all P0 gates intact.

## AntBox Intelligence Full-Stack Extension (Stages 0–10)

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Stage 0 baseline audit (`docs/BASELINE_AUDIT.md`).
  - Stage 1 unified async Gemini + Groq + Mock engine (`app/services/llm/*`, `scripts/ai_provider_status.py`, `scripts/ai_smoke_test.py`, `tests/test_llm_router.py`).
  - Stage 2 inbox safety generalization (`EC-53`–`EC-60`, bringing `extra_cases.json` to `60` executed cases).
  - Stages 3–6 backend platform (`app/models/platform.py`, `app/database/platform_store.py`, `app/services/auth.py`, `app/services/observability.py`, `app/api/v1_routes.py`, `app/api/main.py`, auth/observability tests).
  - React + TypeScript + Vite + Tailwind 8-page frontend (`frontend/`), Vitest tests, and lockfile.
  - Stage 8 technical docs & interview guide (`docs/*`, `README.md`).
  - Stage 9 synthetic demo seeder (`scripts/seed_synthetic_demo.py`), secret scanner (`scripts/secret_scan.py`), `Dockerfile`, `.dockerignore`, `docker-compose.yml`, and `.github/workflows/ci.yml`.
- **Concrete bugs caught and fixed during this extension:**
  1. Live Gemini smoke test returned HTTP 400 (`Unknown name "additional_properties" at 'generation_config.response_schema'`); fixed by recursively stripping `additionalProperties`/`$schema` in `app/services/llm/gemini_provider.py`.
  2. Live Groq smoke test returned HTTP 404 (`llama-3.3-70b-versatile` unavailable to workspace key); queried `client.models.list()` and updated default to `openai/gpt-oss-120b` (strict `json_schema` capable).
  3. Integration test `test_immutable_review_decision_and_inbox_draft_safety` caught a DuckDB column mismatch (`SELECT track` vs actual column `sprint`) in `app/api/v1_routes.py`; fixed immediately.
- **Honest limitations:** Docker CLI/daemon is not installed on this macOS host, so `docker build` was not executed locally. All real-data evaluations remain local only and were never uploaded to public hosting.

## Final UI/UX Simplification & Verification

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Simplifying navigation from 8 primary items down to exactly 5 recruiter-facing sections (`Overview`, `Shortlist`, `Candidates` with consolidated `Needs Review`, `Inbox`, and `Evaluation`) plus a consolidated `Settings` area (`AI Providers`, `Users and Access`, `System Diagnostics`), with backwards-compatible redirects for `/review-queue` and `/ai-control`.
  - Applying the light-default `#F3F3F1` / `#FFFFFF` / `#F47719` design system with optional dark mode and `prefers-reduced-motion: reduce`.
  - Translating internal flag codes, inbox policy keys, release gates, provider states, and sprint score breakdowns into plain English while keeping machine identifiers behind expandable technical disclosures.
  - Adding `inbox_review_status` (`POST /api/v1/inbox/messages/{message_id}/reviewed`), scoped single-requirement funnel fields, location filtering, and honest `verification_status` reporting on AI providers.
  - Expanding `frontend/src/__tests__/app.test.tsx` to 8 Vitest tests and excluding private `docs/INTERVIEW_GUIDE.md` from `scripts/build_submission_package.py` with a deterministic SHA-256 manifest digest.
- **Concrete bugs caught and fixed during this pass:**
  1. **Evaluation UI contract mismatch:** Earlier screenshots showed `undefined/undefined gold matches`, empty conditional recall, `Checked 0` eligibility decisions, and a blank Release Gates card because `frontend/src/api/types.ts` expected legacy keys (`shortlist_overlap`, `eligibility_audit.shortlisted_checked`, `release_gate.gates`, `total_cost_usd`) instead of the actual `evals/models.py` schema (`overlap`, `eligibility_violations.total_shortlisted_checked`, `release_gate.checks`, `total_estimated_cost_usd`). Aligned TypeScript types and `EvaluationCenterPage.tsx` directly to the backend contract, adding explicit `"Not available: no compatible evaluation data was found."` fallbacks.
  2. **Live `GET /api/v1/system/status` HTTP 500 under concurrent requests:** Playwright verification caught `DuckDB ConnectionException` because `system_status()` called `ensure_dev_users_seeded()` (read-write connection) while concurrent dashboard/telemetry `GET` endpoints held `read_only=True` connections. Removed the redundant startup-only seed call from `system_status()` and added regression test `test_system_status_concurrent_read_only_safety`.
  3. **Tablet header & mobile funnel responsiveness:** Visual screenshot inspection caught tight spacing in the `768px` tablet header, fixed-width label overflow in `DotMatrixFunnel` on narrow screens, and CSS Grid `min-width: auto` overflow on `360px` cards containing long `<select>` options. Added `min-w-0` on `Card`, responsive mobile padding, and stacked mobile funnel labels, then verified zero element overflow (`[]`) across all 6 widths (`1440px`, `1280px`, `1024px`, `768px`, `390px`, `360px`) via Playwright (`0` console errors, `0` HTTP errors).
  4. **Static SPA bundle exemption in rate limiter & overlapping `AliasChoices` in `Settings`:** During rapid 6-viewport Playwright navigation, `ObservabilityAndSecurityMiddleware` counted `/assets/*.js` and `/assets/*.css` against the `180 req/min` API bucket; updated `app/services/observability.py` to rate-limit backend API routes (`/api/*`, `/shortlist`, `/inbox/*`) while exempting static assets and SPA document loads. Also separated overlapping `"GEMINI_API_KEY"` `AliasChoices` between `llm_api_key` and `gemini_api_key` in `app/config.py` (`test_no_api_keys_mock_fallback_with_blank_env`).
- **Honest limitations:** Docker CLI is not installed on this macOS host, so container builds were not executed locally. The 3–4 minute demo screen recording remains a manual submission deliverable.






## Two-Page Explainable SaaS Consolidation & AI Assistant

- **Tool used:** Antigravity coding assistant.
- **Parts assisted:**
  - Consolidated the multi-page React frontend into strictly two routes: `/` (`DashboardPage.tsx` with inline sections A–F and `CandidateDetailDrawer.tsx`) and `/assistant` (`AssistantPage.tsx`).
  - Added the controlled conversational assistant backend (`app/models/assistant.py`, `app/services/assistant.py`, `prompts/assistant_v1.txt`, `POST /api/v1/assistant/chat`, `tests/test_assistant.py`) wrapping existing `/api/v1` services with RBAC, explicit confirmation before consequential actions, policy refusals, and audit logging.
  - Hardened `app/services/observability.py` with a 256 KB request body size cap, correlation ID sanitization, and additional security headers (`Permissions-Policy`, `Cross-Origin-Opener-Policy`).
- **Concrete mistakes caught and fixed:**
  1. `tests/test_assistant.py::test_general_question_uses_mock_without_candidate_data` failed initially because the copied `antbox.duckdb` had persisted runtime AI routing settings pointing to a live provider (consuming 571 tokens) instead of `mock`; updated the test to assert zero candidate data leaves the host and zero tokens when running on `mock`/`deterministic`.
  2. Vitest surfaced unhandled `TypeError: scrollRef.current?.scrollIntoView is not a function` in jsdom for `AssistantPage.tsx`; guarded `scrollIntoView` calls with a function check so both real browsers and jsdom pass cleanly.
