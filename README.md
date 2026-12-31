# Alloc8

**Deterministic campaign budget allocation engine, C0–C7 compliance evaluator, and live FastAPI workspace.**

Evaluates marketing requests against 8 read-only SQLite databases and 30 campaign briefs to produce auditable, constraint-compliant spend plans — exposed via both a stdlib-only batch CLI and a real-time web application.

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/)
[![pytest: 25 passed](https://img.shields.io/badge/pytest-25%20passed-brightgreen.svg)](tests/)
[![ruff](https://img.shields.io/badge/lint-ruff-46a2f1.svg)](pyproject.toml)
[![mypy](https://img.shields.io/badge/types-mypy%20clean-2a6db0.svg)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

---

## Performance & Quality Benchmarks

| Metric | Result |
|---|---|
| Sample ground truth match | **37 / 37 (100%)** |
| Evaluator pass rate (C0–C7) | **500 / 500 (100%)** |
| Campaign briefs loaded | **30 / 30 (100%)** |
| Budget / cap / secondary / cutoff violations | **0 / 500** |
| Malformed JSON cells | **0 / 500** |
| Batch runtime (500 cases, no LLM) | **~1.0–2.4s** |
| Automated tests (`pytest`) | **25 / 25 passing** |
| Static checks (`ruff` / `mypy`) | **0 errors / 0 issues (21 files)** |

---

## Quickstart

### Live Web App (API + UI)
```bash
pip install -r code/requirements.txt
python code/server/app.py
# http://127.0.0.1:8000/
```

### Batch CLI (Python 3.11+ stdlib only)
```bash
python code/main.py
# Outputs: output.csv, code/evaluation/evaluation.md, code/evaluation/usage_report.md
```

Optional flags: `--dataset-dir`, `--requests`, `--output`, `--eval-output`, `--usage-output`, `--max-cases`, `--log-level`.

### Static Snapshot Mode (no server)
```bash
python code/frontend/build_data.py && python code/frontend/inject_data.py
# Open code/frontend/index.html
```

---

## Architecture

```
dataset/ (read-only: 8 SQLite DBs, 30 briefs, CSVs, media)
   │
   ▼
code/agent/        data_loader → scopes → metrics → allocator →
                   ab_tests / benchmarks / creatives → rationale → output_builder
   │
   ├──► code/main.py             Batch CLI  → output.csv + evaluation.md + usage_report.md
   └──► code/server/app.py       FastAPI    → /api/* + code/server/runtime.sqlite (approvals & runs)
             │
             ▼
        code/frontend/           Tailwind + vanilla JS UI (LIVE API mode, file:// snapshot fallback)
```

---

## Core Capabilities

| Capability | Implementation |
|---|---|
| **Objectives** | `cost_per_outcome`, `max_confirmed_outcomes`, `net_value` (incl. per-dollar efficiency ranking and full-budget reservation projections from `ad_limits.reason`) |
| **Hard Constraints** | Strict `as_of` cutoff (`reported_on <= as_of`), confirmed-only secondary metric compliance, eligible-only scopes, `max_spend_usd = 0` blocks, ad-level caps, combined shared caps, one-ad-per-scope with cap spillover |
| **Experimentation** | Completed A/B test detection, proposed test designs with `estimated_cost_usd`, `fits_budget`, and `fits_deadline` |
| **Creative & Peers** | Ad copy, CTA, video segment timestamp citations, new creative briefs (`ad_variant_id: null`), non-funded peer delivery benchmarks |
| **Explainability** | Deduplicated `evidence_refs_json` + deterministic rationale (optional `OPENAI_API_KEY` GPT-4o-mini with token/cost tracking and fallback) |
| **Persistence & Reliability** | Read-only SQLite inputs (`mode=ro`), atomic `.tmp` → rename output writes, isolated `runtime.sqlite` for planner approvals & run history |

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health` | Service status, loaded case/brief counts, last run metadata |
| `GET` | `/api/summary` | Live KPIs, pass/fail totals, budget utilization, approval counts |
| `GET` | `/api/cases` | Filterable case queue (`q`, `verdict`, `objective`, `approval`, `limit`, `offset`) |
| `GET` | `/api/cases/{case_id}` | Full case payload, evidence refs, and campaign brief excerpt |
| `POST` | `/api/cases/{case_id}/simulate` | Non-destructive What-If recompute for custom `budget_usd` / `as_of` |
| `POST` | `/api/cases/{case_id}/approve` | Persist approval status (`approved`, `needs_revision`, `pending`) |
| `GET` | `/api/approvals` | Approval audit log |
| `POST` | `/api/run` | Re-run full 500-case pipeline and C0–C7 evaluator |
| `GET` | `/api/comparisons` | A/B tests and peer benchmarks (`kind=all\|analyzed\|proposed\|peer`) |
| `GET` | `/api/export/output.csv` | Download live `output.csv` |

---

## Evaluator Checks (C0–C7)

| Check | Enforcement |
|---|---|
| **C0** | All `*_json` columns parse strictly as JSON arrays |
| **C1** | All allocated scopes are eligible and not `max_spend_usd = 0` |
| **C2** | No blocked ads; scope, ad-level, and combined shared caps respected |
| **C3** | `sum(allocations) + unallocated = budget` (±$0.01), non-negative |
| **C4** | Every funded placement has a confirmed-passing secondary metric |
| **C5** | Primary metric values match recomputed DB figures across all objectives |
| **C6** | Completed A/B tests available by `as_of` appear in `comparisons_json` |
| **C7** | `evidence_refs_json` non-empty with zero post-`as_of` citations |

---

## Project Layout

```
├── .github/workflows/ci.yml   # CI: ruff, mypy, pytest
├── pyproject.toml             # Tooling configuration
├── code/
│   ├── main.py                # Batch CLI entry point
│   ├── agent/                 # Allocation & domain modules
│   ├── evaluator/             # C0–C7 verification + atomic report writer
│   ├── server/                # FastAPI API + SQLite runtime store
│   ├── utils/                 # Atomic CSV writer, JSON & regex utilities
│   ├── frontend/              # Web UI (index, ab-comparisons, evaluator)
│   ├── requirements.txt       # Optional API & LLM dependencies
│   └── .env.example           # Env var template (no secrets)
├── tests/                     # 25 unit, integration, and API tests
├── dataset/                   # Read-only input data (DBs, briefs, CSVs, media)
├── PRD.md                     # Product requirements
└── ARCHITECTURE.md            # Detailed architecture
```

---

## Verification

```bash
python -m pytest -v
ruff check code tests
mypy code/agent code/evaluator code/utils code/server code/main.py
```

## Configuration

| Env Variable | Default | Purpose |
|---|---|---|
| `DATASET_DIR` | `dataset` | Path to read-only dataset directory |
| `OUTPUT_PATH` | `output.csv` | Output CSV destination |
| `OPENAI_API_KEY` | _(unset)_ | Optional; enables GPT-4o-mini rationale with fallback |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model used when `OPENAI_API_KEY` is set |
| `MAX_CASES` | _(all)_ | Limit number of cases processed |
| `LOG_LEVEL` | `INFO` | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` |

## License

MIT
