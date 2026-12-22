# Multi-stage privacy-aware build for AntBox Intelligence (synthetic demo defaults).
# Real candidate datasets and .env secrets are excluded via .dockerignore.

FROM node:22-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LLM_PROVIDER_MODE=mock \
    LLM_OFFLINE_FALLBACK=true \
    ANTBOX_SYNTHETIC_DEMO=true \
    ANTBOX_DB_PATH=/app/data/demo/demo.duckdb \
    ANTBOX_PROMPTS_DIR=/app/prompts

COPY pyproject.toml README.md ./
COPY app ./app
COPY evals ./evals
COPY prompts ./prompts
COPY scripts ./scripts
COPY --from=frontend-builder /build/frontend/dist ./frontend/dist

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir . \
    && mkdir -p /app/data/demo /app/data/processed \
    && python scripts/seed_synthetic_demo.py \
    && useradd --create-home --shell /usr/sbin/nologin antbox \
    && chown -R antbox:antbox /app

USER antbox
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1

CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
