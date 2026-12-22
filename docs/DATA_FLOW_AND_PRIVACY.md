# Data Flow & Privacy Guide

## Privacy Boundaries

| Data Type | May Enter DuckDB? | May Enter Reports/UI? | May Go to External LLM? |
| --- | --- | --- | --- |
| Candidate names / emails / phones | Local gitignored DB only | Never in audit/eval reports; IDs only in v1 API | **Never** |
| Raw resumes (`resumes/*.txt`) | Metadata & verified spans only | Short exact spans only | PII-minimized body excerpts only (`header`, `education`, and injection lines stripped) |
| Sensitive inbox messages (`complaint`, `stipend_question`, `offer_question`, `about_another_student`, `personal_medical`) | Local DB classifications & handoffs | Handoff reason & rules only | **Never** (`llm_skipped_for_privacy=True`) |
| Routine inbox messages | Yes | Safe drafts only (never auto-sent) | Redacted text only (emails, phones, URLs, student IDs, names replaced) |
| API keys (`GEMINI_API_KEY`, `GROQ_API_KEY`) | **Never** | **Never** (booleans only) | Provider auth header only |

## Secret Handling

- `.env` is ignored by `.gitignore` and excluded by `.dockerignore`.
- `PATCH /api/v1/ai/settings` uses Pydantic `extra="forbid"`, rejecting any attempt to submit API keys via HTTP (`422`).
- `redact_sensitive_log_text()` and `sanitize_error_message()` strip `AIza*`, `gsk_*`, and `Bearer *` tokens from logs and telemetry.
- `make secret-scan` scans source files for accidentally pasted keys.

## Public Demo Isolation

`scripts/seed_synthetic_demo.py` creates `data/demo/demo.duckdb` using 5 completely fictional `SYN*` candidates, 2 synthetic requirements, and 6 synthetic inbox messages. The Dockerfile bakes **only** that synthetic DB and displays a permanent `SYNTHETIC DEMO DATA` warning banner in the React UI.
