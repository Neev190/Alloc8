# Alloc8 — Campaign Budget Allocation Agent

Reads marketing requests, enforces eligibility/cap/cutoff constraints against 8 read-only SQLite databases and 30 campaign briefs, and writes structured allocation plans to `output.csv`.

## Setup

Python 3.11+ required. Core deterministic mode uses the Python standard library only.

```bash
# Optional: install openai for LLM-generated rationale
pip install -r code/requirements.txt
```

## Run

From the **repository root**:

```bash
python code/main.py
```

Optional CLI flags (override environment variables):

```bash
python code/main.py \
  --dataset-dir dataset \
  --requests dataset/marketing_requests.csv \
  --output output.csv \
  --eval-output code/evaluation/evaluation.md \
  --usage-output code/evaluation/usage_report.md \
  --max-cases 500 \
  --log-level INFO
```

Outputs (written atomically via `.tmp` rename):
- `output.csv` — 500-row submission file at repo root
- `code/evaluation/evaluation.md` — one C0–C7 PASS/FAIL verdict per case
- `code/evaluation/usage_report.md` — runtime, model call, token, and cost summary

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | _(unset)_ | Enables LLM rationale with token tracking; falls back to template if unset/failing |
| `OPENAI_MODEL` | `gpt-4o-mini` | Model for rationale generation |
| `DATASET_DIR` | `dataset/` | Path to dataset folder |
| `OUTPUT_PATH` | `output.csv` | Output CSV location |
| `LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `MAX_CASES` | _(all)_ | Optional limit for dev/testing |

## Testing

From the repository root:

```bash
pytest
```

## Reproducibility

The pipeline is 100% deterministic when `OPENAI_API_KEY` is unset. When `OPENAI_API_KEY` is set, only the prose `rationale` text varies; all allocation decisions, metric values, and structured JSON fields remain deterministic.
