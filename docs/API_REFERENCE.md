# API Reference

Base URL (local): `http://127.0.0.1:8000` (interactive OpenAPI docs at `/docs`).

## Health & Legacy Phase 3–5 Routes

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Service status, DB readiness, row counts, active provider alias |
| `GET` | `/ready` | Lightweight orchestrator probe (`200` ready / `503` degraded) |
| `POST` | `/shortlist` | Run deterministic shortlist by `requirement_id` or inline `requirement_text` |
| `POST` | `/inbox/classify` | Classify single inbox message (by ID or inline) |
| `POST` | `/inbox/classify/batch` | Classify controlled batch of inbox messages |

## Versioned Platform Routes (`/api/v1`)

In `production` mode every route below (except `/auth/login`) requires `Authorization: Bearer <token>`. In `dev_local` mode a Bearer token is honored when sent; omitting it uses an explicit local dev operator identity.

| Method | Path | Allowed Roles | Description |
| --- | --- | --- | --- |
| `POST` | `/api/v1/auth/login` | Public | Exchange email/password for DB-backed signed Bearer token |
| `POST` | `/api/v1/auth/logout` | Any | Revoke active session token immediately |
| `GET` | `/api/v1/auth/me` | Any | Return authenticated user profile |
| `GET` | `/api/v1/dashboard/summary` | Any | Aggregate DB, eval, provider health, and recent activity |
| `GET` | `/api/v1/candidates` | Any | Search/filter candidates (no PII names/emails returned) |
| `GET` | `/api/v1/candidates/{id}` | Any | 3-way separated view: registration vs resume vs manual decisions |
| `GET` | `/api/v1/requirements` | Any | List all normalized partner requirements |
| `POST` | `/api/v1/requirements/parse` | `admin`, `recruiter` | Preview deterministic requirement parsing & contradictions |
| `GET` | `/api/v1/shortlists` | Any | List persisted shortlist runs |
| `GET` | `/api/v1/shortlists/{run_id}` | Any | Full shortlist, citations, exclusion sample, and trace |
| `POST` | `/api/v1/shortlists/run` | `admin`, `recruiter` | Execute and persist a shortlist run |
| `GET` | `/api/v1/review-queue` | Any | Filter flagged profiles by flag code & severity |
| `POST` | `/api/v1/review-queue/{id}/decisions` | `admin`, `reviewer` | Append immutable human review decision |
| `GET` | `/api/v1/inbox/messages` | Any | List triaged messages, drafts, and mandatory handoffs |
| `PUT` | `/api/v1/inbox/messages/{id}/draft` | `admin`, `recruiter` | Validate & save edited draft (blocks handoffs; never sends) |
| `POST` | `/api/v1/inbox/classify` | `admin`, `recruiter` | Classify one message |
| `GET` | `/api/v1/evaluations/latest` | Any | Read `evals/eval_results.json` (tagged `development_labels`) |
| `GET` | `/api/v1/ai/providers/health` | Any | Non-secret status for Gemini, Groq, Mock |
| `GET` | `/api/v1/ai/telemetry` | Any | Token usage, cost estimates, fallback counts, error categories |
| `PATCH` | `/api/v1/ai/settings` | `admin` | Save non-secret routing prefs (rejects API keys with `422`) |
| `GET` | `/api/v1/traces` | Any | Recent shortlist & inbox execution traces |
| `GET` | `/api/v1/system/status` | `admin` | DB health, table counts, users, audit logs, boolean key status |
