.PHONY: setup ingest audit extract shortlist inbox serve test clean eval ai-provider-status ai-smoke-test seed-demo secret-scan lint typecheck frontend-install frontend-test frontend-build

PYTHON := $(shell if [ -x .venv/bin/python ]; then echo .venv/bin/python; else echo python3; fi)
VENV_PIP := .venv/bin/pip

setup:
	python3 -m venv .venv
	$(VENV_PIP) install --upgrade pip
	$(VENV_PIP) install -e ".[dev]"

ingest:
	$(PYTHON) scripts/ingest_and_audit.py

audit:
	$(PYTHON) scripts/ingest_and_audit.py --audit-only

extract:
	$(PYTHON) scripts/extract_profiles.py

shortlist:
	$(PYTHON) scripts/run_shortlists.py

inbox:
	$(PYTHON) scripts/run_inbox_triage.py

serve:
	$(PYTHON) -m uvicorn app.api.main:app --host 127.0.0.1 --port 8000

test:
	$(PYTHON) -m pytest -v

DATA ?= labels/dev

eval:
	$(PYTHON) -m evals.runner --data $(DATA)

ai-provider-status:
	$(PYTHON) scripts/ai_provider_status.py

ai-smoke-test:
	$(PYTHON) scripts/ai_smoke_test.py

seed-demo:
	$(PYTHON) scripts/seed_synthetic_demo.py

secret-scan:
	$(PYTHON) scripts/secret_scan.py

lint:
	.venv/bin/ruff check --ignore E501 app evals tests scripts

typecheck:
	.venv/bin/mypy --ignore-missing-imports app/services/llm app/models/platform.py app/services/auth.py app/services/observability.py

frontend-install:
	cd frontend && npm ci

frontend-test:
	cd frontend && npm run typecheck && npm run lint && npm run test

frontend-build:
	cd frontend && npm run build

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache __pycache__
	find app tests scripts -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
