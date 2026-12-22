# Deployment Guide

## Privacy-First Rule

Never upload `antbox_ai_pack/`, `data/raw/`, `data/processed/`, `*.pdf`, or `.env` to public hosting or container registries. Public/container deployments must use the synthetic demo database created by `scripts/seed_synthetic_demo.py`.

## Option 1: Local Development (Verified on This Host)

```bash
cp .env.example .env
make setup
make frontend-install
make ingest && make extract && make shortlist && make inbox
make frontend-build
make serve
# Open http://127.0.0.1:8000 (FastAPI serves built React SPA automatically)
```

Or run backend and Vite dev server separately:

```bash
make serve
# In a second terminal:
cd frontend && npm run dev
# Open http://localhost:5173
```

## Option 2: Local Synthetic Demo (No Real Data)

```bash
make seed-demo
ANTBOX_SYNTHETIC_DEMO=true ANTBOX_DB_PATH=data/demo/demo.duckdb make serve
```

## Option 3: Docker / Compose (Requires Docker Installed)

> **Host Note:** Docker CLI/daemon is **not** installed on the development macOS machine where this repository was built, so `docker build` was not executed here. Run the commands below on a machine with Docker Engine/Desktop installed:

```bash
docker compose build
docker compose up -d
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/ready
```

## Production Checklist

1. Set `ANTBOX_AUTH_MODE=production` and generate a strong random `ANTBOX_AUTH_SECRET` (32+ bytes). Startup fails fast if left on the dev default.
2. Restrict `ANTBOX_CORS_ORIGINS` to your exact frontend origin(s).
3. Terminate TLS at a reverse proxy (Caddy/Nginx/Cloud LB).
4. Back up DuckDB atomically (stop writes or copy during quiescent window) to encrypted storage and enforce `ANTBOX_RETENTION_DAYS`.
5. Run `make secret-scan` and `make eval DATA=labels/dev` in CI before deploying.
