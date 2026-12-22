# AI Provider Guide (Gemini + Groq + Mock)

AntBox Intelligence unifies all LLM access under `app/services/llm/`.

## Modules

- `base.py`: `BaseAsyncLLMProvider`, code-fence stripping, strict Pydantic JSON parsing, secret redaction.
- `schemas.py`: `LLMRequest`, `LLMUsage`, `LLMCallResult`, `ProviderHealthStatus`, `ProviderTelemetryRecord`.
- `exceptions.py`: Typed error hierarchy (`auth`, `rate_limit`, `quota_exhausted`, `timeout`, `network`, `malformed_output`, `policy_rejected`, `configuration`).
- `retry.py`: Bounded async exponential backoff **only** for retryable errors (`rate_limit`, `timeout`, `network`). Auth/quota/malformed errors fail fast to secondary failover.
- `cost_tracker.py`: Illustrative public reference rates per 1M tokens (exact `$0.00` for mock).
- `telemetry.py`: Bounded ring buffer + DuckDB `ai_provider_telemetry` (never stores prompts or keys).
- `gemini_provider.py`: Official `google-genai` SDK (`client.aio.models.generate_content`). Strips `additionalProperties` / `$schema` from JSON Schema because Gemini's `response_schema` rejects those Pydantic keys.
- `groq_provider.py`: Official `groq.AsyncGroq` (`max_retries=0` so `LLMRouter` owns retries). Uses strict `json_schema` on supported models (`openai/gpt-oss-120b`, `openai/gpt-oss-20b`, `moonshotai/kimi-k2-instruct`) and `json_object` + Pydantic validation on other models.
- `mock_provider.py`: Deterministic offline provider (`0` tokens, `$0.00`).
- `router.py`: Implements `gemini`, `groq`, `auto`, and `mock` modes.

## Environment Variables

```bash
LLM_PROVIDER_MODE=mock          # gemini | groq | auto | mock
LLM_PRIMARY_PROVIDER=gemini     # gemini | groq
LLM_SECONDARY_PROVIDER=groq     # gemini | groq | none
LLM_OFFLINE_FALLBACK=true       # true | false

GEMINI_API_KEY=...
GEMINI_MODEL=gemini-2.5-flash

GROQ_API_KEY=...
GROQ_MODEL=openai/gpt-oss-120b

LLM_TIMEOUT_SECONDS=30.0
LLM_MAX_RETRIES=2
LLM_MAX_OUTPUT_TOKENS=2048
```

## Model Discovery Finding (Live Verification)

During Stage 1 verification, `llama-3.3-70b-versatile` returned `404 model_not_found` for the workspace's Groq key. Querying `client.models.list()` showed `openai/gpt-oss-120b` and `openai/gpt-oss-20b` are accessible, so `DEFAULT_GROQ_MODEL` was updated to `openai/gpt-oss-120b` (which also supports strict `json_schema`).

## Commands

```bash
make ai-provider-status   # Non-secret configuration & readiness check
make ai-smoke-test        # Synthetic-only Gemini solo, Groq solo, both failovers, mock fallback
```
