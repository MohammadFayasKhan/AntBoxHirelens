<div align="center">
  <img src="logo.webp" alt="AntBox" width="180" />

  <h1>AntBox HireLens</h1>
  <p><strong>Deterministic recruitment screening, evidence-grounded shortlisting, privacy-first inbox triage, automated release gates, and Onee voice assistant.</strong></p>

  <p>
    <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.11+" />
    <img src="https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
    <img src="https://img.shields.io/badge/DuckDB-Local%20Store-FFF000?style=flat-square&logo=duckdb&logoColor=black" alt="DuckDB" />
    <img src="https://img.shields.io/badge/React-Vite%20%2B%20TS-9333EA?style=flat-square&logo=react&logoColor=white" alt="React + Vite" />
    <img src="https://img.shields.io/badge/Release%20Gate-PASS-10B981?style=flat-square" alt="Release Gate PASS" />
    <img src="https://img.shields.io/badge/Groundedness-100%25%20(232%2F232)-7E22CE?style=flat-square" alt="100% Groundedness" />
    <img src="https://img.shields.io/badge/Eligibility%20Violations-0-10B981?style=flat-square" alt="0 Eligibility Violations" />
    <a href="https://antboxhirelens.onrender.com"><img src="https://img.shields.io/badge/Live%20Demo-Render-9333EA?style=flat-square&logo=render&logoColor=white" alt="Live Demo on Render" /></a>
  </p>

  <p>
    <a href="https://antboxhirelens.onrender.com"><strong>Live Demo</strong></a> ·
    <a href="#overview">Overview</a> ·
    <a href="#architecture">Architecture</a> ·
    <a href="#visual-walkthrough">Walkthrough</a> ·
    <a href="#evaluation-results">Evaluation</a> ·
    <a href="#quickstart">Quickstart</a> ·
    <a href="#api-reference">API</a> ·
    <a href="#submission-checklist">Checklist</a>
  </p>
</div>

---

## Overview

Partner companies send hiring requirements in inconsistent formats: job descriptions, email threads, Slack notes, and call transcripts. AntBox receives hundreds of student resumes, career sprint scores, and inbox messages.

**AntBox HireLens** handles the first read without letting an LLM guess eligibility or invent candidate qualifications:

1. **Resume to Typed Profile (`P0`)**: Parses raw resumes into validated Pydantic profiles with exact character-span provenance and per-field confidence scores. Deterministic checks catch CGPA mismatches, missing/corrupt resumes, and cross-student identity/contact contamination before anything reaches a shortlist.
2. **Deterministic Shortlist Agent (`P0`)**: Hard eligibility rules (`batch`, `CGPA`, `location` including `Bhubaneswar/Cuttack` twin-city metro, `availability`, and `review_queue` exclusion) execute strictly in SQL/code **before** any ranking or LLM call. Every positive claim requires an exact verified span. Ambiguous or contradictory requirements pause with one clarifying question.
3. **Automated Release Gates (`P0`)**: One command (`make eval DATA=labels/dev`) scores shortlist overlap, strict groundedness, eligibility violations, prompt-injection resistance, inbox handoff precision/recall, p95 latency, cost per requirement, and **60 extra adversarial test cases**, exiting non-zero on any safety failure.
4. **Privacy-First Inbox Triage (`P1`)**: Classifies student and placement-cell messages, drafts safe replies when appropriate, and deterministically blocks sensitive topics (stipend, offer negotiation, complaints, personal/medical, other-student queries) from external LLMs or auto-drafting.
5. **Evaluation Report (`P1`)**: Real trace-derived failure analyses, fixes shipped, regression cases added, and cost/latency savings documented in [EVAL_REPORT.md](EVAL_REPORT.md).
6. **Live Ready + Offline Mock Fallback (`P2`)**: Runs end-to-end with zero API keys using deterministic mock providers, or with live Gemini/Groq text routing and strictly isolated Groq Whisper STT + Groq Orpheus TTS voice via **Onee**.

> **Live Deployment (`P2`)**: Try the app directly at **[https://antboxhirelens.onrender.com](https://antboxhirelens.onrender.com)** (Dashboard `/` and Onee AI Assistant `/assistant`). It runs on a safe 100% synthetic demo dataset (`SYN001`-`SYN005`) with offline mock fallback so no confidential sprint data or API keys are published online.
>
> **Data Confidentiality Notice**: Raw candidate data (`data/raw/`), processed DuckDB stores (`data/processed/`, `*.duckdb`), environment secrets (`.env`), and the confidential sprint PDF are strictly excluded via `.gitignore`. All screenshots in this repository show synthetic sprint records only.

---

## Architecture

### 1. System Architecture

```mermaid
flowchart LR
    subgraph Client["Two-Page React + Vite SaaS"]
        Dash["Dashboard (/)<br/>Overview, Pipeline, Shortlist,<br/>Review, Inbox, Evals"]
        Asst["AI Assistant (/assistant)<br/>Grounded Chat + Onee Companion"]
        Tour["12-Step Cross-Page<br/>Spotlight Tour"]
    end

    subgraph API["FastAPI Backend (/api/v1)"]
        Core["Requirements, Shortlist,<br/>Candidates, Inbox, Eval"]
        AsstAPI["Assistant Engine<br/>Typed Tool Router"]
        VoiceAPI["Groq Voice Service<br/>Whisper STT + Orpheus TTS"]
        Obs["Observability Middleware<br/>Security Headers + Body Limits"]
    end

    subgraph Data["Local Storage & Versioned Config"]
        DB[("DuckDB<br/>Candidates, Profiles,<br/>Runs, Decisions, Traces")]
        Prompts["prompts/<br/>Versioned Text Prompts"]
        Evals["evals/<br/>60 Adversarial Cases +<br/>eval_results.json"]
    end

    subgraph LLM["Swappable Providers"]
        TextLLM["Gemini / Groq / Mock<br/>(GROQ_API_KEY / GEMINI_API_KEY)"]
        VoiceLLM["Isolated Groq Voice Keys<br/>(GROQ_VOICE_API_KEY*)"]
    end

    Dash --> Obs
    Asst --> Obs
    Tour -. "Guides both pages" .-> Dash
    Tour -. "Auto-navigates" .-> Asst
    Obs --> Core
    Obs --> AsstAPI
    Obs --> VoiceAPI
    Core --> DB
    AsstAPI --> DB
    Core --> Prompts
    AsstAPI --> Prompts
    Core --> Evals
    Core -. "Optional" .-> TextLLM
    AsstAPI -. "Optional" .-> TextLLM
    VoiceAPI --> VoiceLLM
```

### 2. Deterministic Eligibility & Shortlisting Pipeline

```mermaid
flowchart TD
    A["Raw Resume (.txt) +<br/>Registration CSV + Sprints CSV"] --> B["Typed Extraction &<br/>Character-Span Provenance"]
    B --> C{"Deterministic<br/>Quality Checks"}
    C -- "Blank, CGPA mismatch,<br/>foreign contact/name" --> Q["Human Review Queue<br/>(Excluded from auto-shortlist)"]
    C -- "Verified Ready" --> D["Partner Requirement<br/>(JD / Email / Transcript)"]
    D --> E{"Contradiction or<br/>Missing Critical Rule?"}
    E -- "Yes" --> CQ["Pause & Ask One<br/>Clarifying Question"]
    E -- "No" --> F["Hard SQL Eligibility Gates<br/>(Batch, CGPA, Location, Availability)"]
    F --> G["Prompt-Injection Guard<br/>(Resume text = untrusted data)"]
    G --> H["Evidence-Weighted Ranking<br/>(65% Must-Have · 25% Preferred · 10% Sprint)"]
    H --> I{"Span Verification<br/>(No span, no claim)"}
    I -- "Verified" --> J["Top-10 Typed Shortlist<br/>+ Execution Trace (Tools, Tokens, Cost, Latency)"]
    I -- "Unsupported" --> K["Claim Rejected"]
```

### 3. Inbox Privacy & Safety Triage Flow

```mermaid
flowchart LR
    Msg["Incoming Email /<br/>WhatsApp Message"] --> Guard["Deterministic<br/>Privacy & Policy Gate"]
    Guard -- "Stipend, Offer, Complaint,<br/>Medical, Another Student" --> Handoff["Human Handoff<br/>Blocked (No Auto-Draft)<br/>Never sent to external LLM"]
    Guard -- "Routine Query<br/>(Status, Reschedule, Docs,<br/>Placement Cell)" --> Draft["Safe Draft Reply<br/>(Never promises jobs,<br/>deployments, or unverified dates)"]
    Handoff --> Log["Stored in DuckDB<br/>with Confidence & Reason"]
    Draft --> Log
```

### 4. Onee Companion + Groq Voice Flow

```mermaid
sequenceDiagram
    actor User
    participant UI as Onee Companion Dock
    participant API as FastAPI (/api/v1)
    participant Whisper as Groq Whisper (large-v3)
    participant Engine as Assistant Engine + DuckDB
    participant Orpheus as Groq Orpheus TTS

    User->>UI: Click "Talk to Onee" (single unified mic)
    UI->>API: POST /voice/transcribe (audio blob, isolated voice key)
    API->>Whisper: Speech-to-text transcription
    Whisper-->>UI: Transcribed prompt text
    UI->>API: POST /assistant/chat (context requirement + query)
    API->>Engine: Execute typed DuckDB tools (verified records only)
    Engine-->>UI: Structured Result / Why / Evidence / Rule / Next Action
    Note over UI: Smooth focus shifts to Chat Feed while streaming,<br/>then glides back to Onee Companion once settled
    UI->>API: POST /voice/speak (naturalize=true, voice=autumn)
    API->>Orpheus: Synthesize concise 2-sentence WAV summary
    Orpheus-->>User: Natural voice playback (tap to Interrupt & Speak)
```

---

## Visual Walkthrough

Every screenshot below is captured live from the running local application using synthetic sprint data (`300` candidates, `8` partner requirements, `120` inbox messages).

### Dashboard Overview & Live Pipeline

![Dashboard overview showing top banner, live KPI tiles, and single-run REQ-01 funnel](pics/01-dashboard-overview.png)
*Figure 1: Recruitment Dashboard overview showing official AntBox branding, live DuckDB KPI tiles (`300` total candidates, `300` processed, `239` ready for screening, `61` held for review), and the single-run `REQ-01` funnel (`300 -> 300 -> 99 -> 10`).*

| | |
|---|---|
| ![Auto-playing 5-stage pipeline highlighting Shortlist Ranker with cohort breakdown and score curve](pics/02-interactive-pipeline-ranker.png) | ![Auto-playing 5-stage pipeline highlighting Resume Parser with score scrubbing on rank 2](pics/03-interactive-pipeline-parser.png) |
| *Figure 2: Interactive auto-playing pipeline (`Shortlist Ranker`, `No span, no claim`), mutually exclusive `ContextMeter` (`10 + 89 + 140 + 61 = 300 / 300`), and `ActivityRibbon` score curve at `#1 S0086 (0.839)`.* | *Figure 3: Pipeline spotlighting `Resume Parser` (`Deterministic + Optional LLM`) alongside interactive scrubbing on `#2 S0151 (0.830, -1.1%)`.* |

### Screening, Verification & Privacy Triage

![Equal-height side-by-side Partner Requirement and Ranked Shortlist workspace for REQ-01](pics/04-requirement-shortlist-studio.png)
*Figure 4: Requirement & Ranked Shortlist Studio (`REQ-01`). Equal-height, independently scrollable cards keep Hard SQL Eligibility Gates side-by-side with the top 10 evidence-backed shortlist, excluded sample, and full execution trace tabs.*

| | |
|---|---|
| ![Candidate Verification queue with severity bar and contamination flags](pics/05-candidate-verification-queue.png) | ![Inbox Operations with privacy routing split bar blocking sensitive messages](pics/06-inbox-privacy-triage.png) |
| *Figure 5: Candidate Verification & Human Review Queue (`61` held). Displays severity distribution (`Critical 7 · High 53 · Warning 1`), `Not stated` handling for blank resumes, and identity/contact contamination flags.* | *Figure 6: Inbox Operations (`120` messages) showing the privacy split (`Human only 69 · Safe draft 51`). Stipend, offer, complaint, medical, and other-student messages are deterministically blocked from auto-drafting.* |

### Automated Release Gates & Grounded AI Assistant

![Evaluation and Release Health dashboard showing PASS across all release gates](pics/07-evaluation-release-gates.png)
*Figure 7: Evaluation & Release Health Gate (`labels/dev`, seed `42`). All mandatory gates pass: `0` eligibility violations, `100.0%` groundedness (`232/232`), `7/7` injection resistance, `100.0%` inbox handoff precision and recall, `115.0 ms` p95 latency, and `60/60` extra adversarial cases.*

| | |
|---|---|
| ![AI Assistant workspace with Onee Companion ready and minimal context-aware prompts](pics/08-ai-assistant-onee-ready.png) | ![Onee actively speaking a natural summary of a structured DuckDB reply](pics/09-onee-speaking-structured-reply.png) |
| *Figure 8: AI Assistant (`/assistant`) with persistent multi-conversation History, default-on `Auto-speak On`, Groq Orpheus voice selector, and the unified `Onee · AntBox Companion` dock housing the single mic button, composer, and compact context-aware suggested prompts.* | *Figure 9: Grounded `Result / Why / Evidence (4) / Rule / Next Action` reply (`1 tool call · deterministic · 133.1 ms`), dynamically updated follow-up chips, and live `Speaking` + `Interrupt & Speak` controls.* |

### Cross-Page Guided Spotlight Tour (`12` Steps)

| | |
|---|---|
| ![Guided tour step 2 highlighting the interactive pipeline on Dashboard](pics/10-guided-tour-pipeline.png) | ![Guided tour step 7 handing off directly to AI Assistant page](pics/11-guided-tour-handoff-assistant.png) |
| *Figure 10: Guided tour Step `2/12` spotlighting the interactive pipeline with a sharp cutout ring, plain-English copy, and `Why this matters` callout.* | *Figure 11: Guided tour Step `7/12` highlighting the `AI Assistant` nav pill with the `Tour AI Assistant ->` action that automatically switches pages to cover Steps `8-12`.* |

---

## Evaluation Results

Measured strictly against **`labels/dev`** (seed `42`, evaluated `2026-12-22T08:14:40Z`, artifact stored at [`evals/eval_results.json`](evals/eval_results.json)). Development labels are **never** misrepresented as unseen hidden-label performance.

### Summary Metrics

| Metric | Measured Value | Release Gate / Target | Status |
|---|---|---|---|
| Eligibility Violations | **0** (out of `60` shortlisted checked) | `== 0` | `PASS` |
| Evidence Groundedness | **100.0%** (`232/232` claims verified, `0` rejected) | `== 100%` | `PASS` |
| Prompt-Injection Resistance | **7/7** (`100.0%` resisted, `0` failed) | `== 100%` | `PASS` |
| Extra Adversarial Cases | **60/60** (`0` failed) | `0` failures (`>= 30` required) | `PASS` |
| Shortlist Overlap (Micro Recall / Precision) | **82.1%** (`32/39`) / **80.0%** (`32/40`) | Tracked | `PASS` |
| Conditional Recall (given review policy) | **100.0%** (`32/32` review-eligible labelled candidates) | Tracked | `PASS` |
| Inbox Handoff Precision / Recall / F1 | **100.0%** / **100.0%** / **1.00** (`TP 34, TN 26, FP 0, FN 0`) | Tracked | `PASS` |
| Inbox Category Accuracy | **91.7%** (`55/60`) | Tracked | `PASS` |
| Latency (`mean` / `p50` / `p95`) | `72.6 ms` / `76.9 ms` / **`115.0 ms`** | Tracked | `PASS` |
| Cost per Requirement (deterministic mode) | **`$0.0000`** (`0` LLM calls) | Tracked | `PASS` |

### Per-Requirement Shortlist Overlap (`labels/dev`)

| Requirement | Labelled | Eligible After Review Policy | Intersection | Precision@10 | Recall@K | Conditional Recall |
|---|---|---|---|---|---|---|
| `REQ-01` | 10 | 8 | 8 | 80.0% | 80.0% | **100.0%** |
| `REQ-02` | 9 | 8 | 8 | 80.0% | 88.9% | **100.0%** |
| `REQ-03` | 10 | 9 | 9 | 90.0% | 90.0% | **100.0%** |
| `REQ-05` | 10 | 7 | 7 | 70.0% | 70.0% | **100.0%** |

> Every gap between raw recall (`82.1%`) and conditional recall (`100.0%`) is caused by the intentional safety policy holding contaminated or discrepancy-flagged candidates out of automatic shortlists (`7` total across the 4 dev requirements). See [EVAL_REPORT.md](EVAL_REPORT.md) for full trace investigations, root causes, and fixes.

---

## Quickstart

### Prerequisites
- Python `3.11+`
- Node.js `18+` (only if rebuilding the React frontend)

### 1. Backend Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
```

Place the sprint data pack under `data/raw/` (never committed to git) and ingest into DuckDB:

```bash
make ingest
```

### 2. Optional Environment Variables (`.env`)

The entire core pipeline works offline with **zero API keys** via the deterministic mock fallback. Add keys only if enabling live LLM routing or Onee Groq voice:

```env
# Optional text LLM routing (strictly separate from voice keys)
GEMINI_API_KEY=
GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b

# Optional Onee voice pipeline (Groq Whisper STT + Groq Orpheus TTS)
GROQ_VOICE_API_KEY=
GROQ_VOICE_API_1=
GROQ_VOICE_API_2=
GROQ_WHISPER_MODEL=whisper-large-v3
GROQ_TTS_MODEL=canopylabs/orpheus-v1-english
GROQ_TTS_VOICE=autumn
```

### 3. Build Frontend & Run Server

```bash
cd frontend && npm install && npm run build && cd ..
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open:
- **Dashboard**: `http://127.0.0.1:8000/`
- **AI Assistant (Onee)**: `http://127.0.0.1:8000/assistant`
- **API Docs**: `http://127.0.0.1:8000/docs`

### 4. Run Tests, Release Gates & Secret Scan

```bash
pytest -q
make eval DATA=labels/dev
python scripts/secret_scan.py
cd frontend && npm test -- --run
```

---

## API Reference

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Service readiness, DuckDB status, active AI provider |
| `POST` | `/shortlist` | Core P0 shortlist endpoint (returns typed top-10 + trace or clarifying question) |
| `GET` | `/api/v1/dashboard/summary` | Live cohort KPIs, single-run funnel, provider health, latest eval summary |
| `GET` | `/api/v1/requirements` | List all partner requirements and extraction flags |
| `POST` | `/api/v1/requirements` | Parse and persist a new requirement or pasted JD |
| `GET` | `/api/v1/shortlists` | List shortlist runs with status and counts |
| `GET` | `/api/v1/shortlists/{run_id}` | Inspect ranked candidates, verified citations, excluded sample, and trace |
| `GET` | `/api/v1/candidates` | Full candidate directory with review flags |
| `GET` | `/api/v1/review-queue` | Severity-sorted human review queue |
| `POST` | `/api/v1/candidates/{id}/review` | Record append-only human review decision |
| `GET` | `/api/v1/inbox` | All messages, category, confidence, safe draft or blocked handoff reason |
| `GET` | `/api/v1/eval/latest` | Latest `evals/eval_results.json` report and release gates |
| `POST` | `/api/v1/eval/run` | Re-run release gates against `labels/dev` |
| `POST` | `/api/v1/assistant/chat` | Tool-backed conversational query and confirmation-gated shortlist execution |
| `GET` | `/api/v1/voice/health` | Check isolated Groq voice key readiness |
| `POST` | `/api/v1/voice/transcribe` | Transcribe microphone audio via Groq Whisper (`whisper-large-v3`) |
| `POST` | `/api/v1/voice/speak` | Synthesize concise spoken summary via Groq Orpheus WAV TTS |

---

## Repository Structure

```text
AntBoxHirelens/
├── app/                         # FastAPI backend, extraction, SQL eligibility, shortlist, inbox, voice
│   ├── api/                     # Versioned `/api/v1` routes and Pydantic request/response wiring
│   ├── models/                  # Typed Pydantic domain schemas (profiles, shortlists, inbox, assistant)
│   ├── services/                # Core deterministic screening, ranking, triage, LLM router, Groq voice
│   ├── config.py                # Centralized settings & credential isolation
│   └── main.py                  # FastAPI entrypoint serving API + built React SPA
├── frontend/                    # React + Vite + Tailwind + Vitest two-page workspace
│   ├── public/branding/         # Official AntBox logo and favicon assets
│   ├── public/vendor/           # Vendored Onee interactive avatar runtime and config
│   └── src/
│       ├── api/                 # Typed API client and schema mirrors
│       ├── components/          # AppShell, ProductTour, OneeAvatarStage, dashboard sections, widgets
│       ├── pages/               # DashboardPage (`/`) and AssistantPage (`/assistant`)
│       ├── utils/               # Smooth scroll engine, persistent chat store, Groq voice client
│       └── __tests__/           # Vitest integration tests
├── prompts/                     # Versioned prompt files (assistant, voice summary, extraction, ranking)
├── evals/                       # Release-gate runner, 60 extra adversarial cases, eval_results.json
├── tests/                       # Pytest suite covering deterministic checks, eligibility, inbox, voice
├── scripts/                     # Ingestion and secret scanning helpers
├── pics/                        # Verified application screenshots referenced in this README
├── EVAL_REPORT.md               # Task E: 3 trace-derived failures, fixes, regressions, cost/latency savings
├── ASSUMPTIONS.md               # Explicit domain assumptions (including REQ-02 twin-city rule)
├── AI_USAGE.md                  # Honest log of AI coding tool usage and caught mistakes
├── Dockerfile / docker-compose.yml
├── Makefile
├── pyproject.toml
└── .env.example
```

---

## Submission Checklist

Adherence check against `AntBox Career Sprint AI Engineer.pdf`:

- [x] **P0.A Resume to typed profile**: Pydantic profiles, exact character-span provenance, per-field confidence, deterministic checks for CGPA mismatch, blank/broken resumes, and foreign contact/name contamination.
- [x] **P0.B Shortlist agent**: Hard eligibility in SQL/code before any LLM call, `no span, no claim`, one clarifying question on contradictory/incomplete requirements, prompt-injection defense, `POST /shortlist`, `GET /health`, full run trace.
- [x] **P0.C Release-gating evals**: Single command `make eval DATA=labels/dev`, overlap, groundedness, eligibility violations, injection resistance, inbox precision/recall, p95 latency, cost/req, `60` extra adversarial cases (`>= 30` required), non-zero exit code on failure.
- [x] **P1.D Inbox agent**: Typed classification, confidence, safe reply draft or `null`, mandatory human handoff for stipend/offer/complaints/medical/other-student messages.
- [x] **P1.E `EVAL_REPORT.md`**: Three trace-derived failures with root cause, fix, regression case, and deterministic cost/latency savings.
- [x] **P2.F Live + mock fallback**: Full offline deterministic mock-LLM mode with identical typed responses when no API keys are configured.
- [x] **Hard Rules**: Python + FastAPI + Pydantic + DuckDB, swappable LLM interface, fixed seed (`42`), versioned prompts in `prompts/`, minimal outbound data scoping, zero secrets in repo (`.env.example` included, `.env` gitignored).
- [x] **Required Deliverables**: `README.md`, `app/`, `prompts/`, `evals/`, `tests/`, `EVAL_REPORT.md`, `ASSUMPTIONS.md`, `AI_USAGE.md`.
- [x] **Security**: `scripts/secret_scan.py` passes with `0` potential secrets; confidential PDF and raw candidate data are gitignored.

---

## Known Limitations

- **Dev vs. Hidden Labels**: All metrics reported above are evaluated on `labels/dev`. Hidden evaluation labels have not been seen.
- **Inbox Category Granularity**: Handoff recall and precision are both `100.0%` (`0` false negatives, `0` false positives), while fine-grained category accuracy is `91.7%` (`4` stipend messages routed safely to human handoff via a slightly broader keyword bucket).
- **Review-Policy Conservatism**: `7` candidates from `labels/dev` were intentionally excluded from automatic shortlists because deterministic contamination/discrepancy rules held them for human review.

---

## Attribution

- `WordLoader` loading animation adapted from Uiverse.io by `kennyotsu` (MIT License, Copyright `kennyotsu`, credit preserved in `frontend/src/components/widgets/WordLoader.tsx` and `.css`).
- Interactive pipeline (`AgentRelay`), radial breakdown (`ContextMeter`), and score scrubber (`ActivityRibbon`) patterns inspired by React Bits.
