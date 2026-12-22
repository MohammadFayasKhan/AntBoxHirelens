# Testing Guide

## Backend Checks

```bash
make test             # Full pytest suite (offline; no API keys required)
make lint             # Ruff lint across app, evals, tests, scripts
make typecheck        # mypy across new platform & LLM engine modules
make secret-scan      # Scans repo source files for accidental API key literals
make eval DATA=labels/dev   # Release-gating evaluator (exit 0 pass / 1 gate fail / 2 infra error)
```

## Live AI Provider Checks (Requires Keys in `.env`)

```bash
make ai-provider-status
make ai-smoke-test
```

Uses **strictly synthetic payloads** (never candidate data or PII) to verify Gemini solo, Groq solo, Gemini → Groq failover, Groq → Gemini failover, and both-down → Mock fallback.

## Frontend Checks

```bash
cd frontend
npm run typecheck     # TypeScript strict check
npm run lint          # ESLint
npm run test          # Vitest + React Testing Library
npm run build         # Production Vite build
```

## Key Failure Scenarios Covered

- Ineligible candidate leaked into shortlist → `exit=1` (`test_eval_gates.py`)
- Corrupted/shifted/hallucinated/cross-candidate evidence citation → `exit=1` (`test_eval_gates.py`, `EC-21`–`EC-25`)
- Malicious resume prompt injections → detected, resisted, never auto-disqualified (`EC-14`–`EC-20`)
- Gemini/Groq timeout retry, non-retryable auth/quota fast failover, malformed JSON, both providers down → truthful mock fallback (`test_llm_router.py`)
- Production default secret rejection, 401 unauthenticated, 403 RBAC per role, logout revocation, immutable review decisions, blocked mandatory-handoff draft edits, key rejection on `PATCH /ai/settings` (`test_platform_api_and_auth.py`)
- Missing DB (`/health` degraded, `/ready` 503), rate limiter (`429`), security headers, correlation IDs, secret log redaction (`test_observability_and_failures.py`)
