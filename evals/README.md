# AntBox Release-Gating Evaluation Suite (`evals/`)

Run the reproducible evaluation and release gate against `labels/dev` (or any hidden evaluation directory sharing `shortlists.csv` and optional `inbox_labels.csv`):

```bash
make eval DATA=labels/dev
```

## How It Works (Zero Label Leakage, Zero PII)

1. Copies `data/processed/antbox.duckdb` into an isolated temporary directory so existing tables are never mutated.
2. Runs `ShortlistAgent` across all 8 partner requirements and `InboxAgent` across all 120 inbox messages **before** loading any label files.
3. Loads `shortlists.csv` and `inbox_labels.csv` from `DATA` and computes shortlist overlap (including conditional recall after the human-review safety gate), byte-exact citation groundedness, hard eligibility audits, clean-vs-injected prompt-injection resistance, inbox handoff precision/recall/F1, and P50/P95 latency & cost from persisted execution traces.
4. Executes all **60** synthetic and adversarial test cases in `evals/extra_cases.json` via `evals/extra_cases_runner.py`.
5. Writes strictly aggregate, zero-PII reports to `evals/eval_results.json` and `evals/eval_results.md`.

## Process Exit Codes

- `0`: All 4 release gates passed (`0` eligibility violations, `100.00%` groundedness, `100.00%` prompt-injection resistance, `60/60` extra adversarial cases passing).
- `1`: One or more release gates failed.
- `2`: Infrastructure or input error (missing DuckDB, missing labels directory, or malformed CSV).
