# Architecture Guide

AntBox Intelligence is a full-stack recruitment intelligence and operations platform built on top of the original AntBox Shortlist Agent (Phases 1–5).

```mermaid
flowchart TB
    subgraph Client["React + TypeScript Frontend (frontend/)"]
        UI["8 SaaS Pages: Dashboard, Shortlist Studio, Candidate Intelligence, Review Queue, Inbox Ops, Evaluation Center, AI Control, System & Audit"]
    end

    subgraph API["FastAPI Service (app/api/)"]
        MW["Observability & Security Middleware (Correlation ID, Rate Limit, Headers, CORS)"]
        V1["/api/v1/* (RBAC, Typed Pydantic v2)"]
        LEG["Legacy /health, /ready, /shortlist, /inbox/classify"]
    end

    subgraph Core["Deterministic Core (Zero LLM Control Over Eligibility/Ranking)"]
        ING["Ingestion & Audit (app/ingestion/)"]
        EXT["Resume Extraction & Span Grounding (app/extraction/)"]
        REQ["Requirement Parser & Contradiction Detector"]
        ELG["DuckDB SQL Hard Eligibility Engine"]
        RNK["65/25/10 Demonstrated-Evidence Ranker"]
        GRD["Independent Groundedness Validator"]
        INB["3-Layer Inbox Policy & Draft Safety Guard"]
    end

    subgraph LLM["Unified Async AI Router (app/services/llm/)"]
        RTR["LLMRouter (gemini | groq | auto | mock)"]
        GEM["GeminiAsyncProvider (google-genai)"]
        GRQ["GroqAsyncProvider (AsyncGroq)"]
        MCK["MockAsyncProvider (offline deterministic)"]
    end

    DB[("DuckDB (26 Assignment + 7 Platform Tables)")]
    EVAL["Release-Gating Evaluator (evals/, exit 0/1/2)"]

    UI --> MW --> V1 & LEG
    V1 & LEG --> Core
    Core --> DB
    EXT -.->|"PII-minimized excerpts only"| RTR
    INB -.->|"Routine non-sensitive drafts only"| RTR
    RTR --> GEM & GRQ & MCK
    EVAL --> Core
    EVAL --> DB
```

## Key Architectural Principles

1. **Deterministic-First Decisions:** Hard eligibility (`batch`, `effective_cgpa = min(form, resume)`, location, availability, human-review exclusion) and ranking (`65%` must-have / `25%` nice-to-have / `10%` sprint) execute purely in Python and DuckDB SQL. No LLM can ever alter eligibility or override a human-review hold.
2. **Exact Source Provenance:** Unmodified resume `.txt` files are preserved byte-for-byte with SHA-256 hashes. Every evidence span is verified with `original_text[start_char:end_char] == quote`.
3. **Privacy-Preserving Dual-Provider AI:** `LLMRouter` sits behind one async interface supporting `gemini` (`google-genai`), `groq` (`AsyncGroq`), `auto` failover, and `mock` fallback. High-risk inbox messages (`complaint`, `stipend_question`, `offer_question`, `about_another_student`, `personal_medical`) and prompt-injection lines never reach external models.
4. **Additive Storage:** All 26 original Phase 1–5 DuckDB tables remain untouched. Platform features add 7 separate tables in `app/database/platform_store.py`. Human review decisions are append-only so source records are never silently overwritten.
5. **Single-Instance Scope & Scaling Note:** DuckDB excels for local analytics and single-instance deployments. For high-concurrency multi-writer SaaS production, migrate transactional tables (`users`, `auth_sessions`, `human_review_decisions`, `audit_logs`) behind a repository interface backed by PostgreSQL. (PostgreSQL is **not** implemented or claimed here.)
