# Architecture Document
## Alloc8 — Campaign Budget Allocation Agent
**Version:** 1.0  
**Date:** 2026-12-12  
**Based on:** PRD.md v1.0, Stitch design (project 6622033009239945549)

---

## 1. Recommended Tech Stack

| Layer | Choice | Reason |
|---|---|---|
| **Agent runtime** | Python 3.11 | Already installed; stdlib covers all DB and CSV needs without extra deps |
| **Data storage** | SQLite (8 existing `.sqlite` files) | All inputs are pre-supplied; no migration or server needed |
| **CSV output** | Python `csv` stdlib | Zero deps; handles quoting edge cases with `QUOTE_ALL` |
| **JSON handling** | Python `json` stdlib | Built-in; compact `separators=(',',':')` for single-line cells |
| **Text parsing** | Python `re` stdlib | Needed for extracting `outcome_value_usd` from question text |
| **LLM rationale (V2)** | `openai` v2.24.0 (already installed) | Available in env; GPT-4o-mini is fast and cheap for templated prompts |
| **Evaluator** | Pure Python (same process) | Reuses all DB connections; no extra framework needed |
| **Dependency management** | `requirements.txt` (pinned) | Simple, universally understood, no build tool required |

> No frontend, no server, no database migrations, no cloud hosting. This is a batch pipeline — input CSV in, output CSV out.

---

## 2. Folder and File Structure

```
d:\HRNK_ORC\                          ← repo root
│
├── output.csv                         ← GENERATED — 500-row submission file
├── log.txt                            ← append-only dev transcript
├── HANDOFF.md
├── PRD.md
├── ARCHITECTURE.md                    ← this file
├── AGENTS.md
├── SUBMISSION.md
├── README.md
│
├── dataset/                           ← READ-ONLY — do not modify
│   ├── marketing_requests.csv
│   ├── sample_marketing_requests.csv
│   ├── sample_output.csv
│   ├── output.csv                     ← blank header template
│   ├── output_json.md
│   ├── campaign_briefs/
│   │   ├── starbucks.md
│   │   ├── ikea.md
│   │   └── ... (30 total)
│   ├── case_scopes.sqlite
│   ├── ads.sqlite
│   ├── ad_limits.sqlite
│   ├── delivery_report.sqlite
│   ├── outcome_reports.sqlite
│   ├── secondary_reports.sqlite
│   ├── ab_tests.sqlite
│   ├── video_segment_metrics.sqlite
│   └── media/
│       └── <brand>/<filename>.jpg|mp4
│
└── code/                              ← SUBMISSION — goes into code.zip
    │
    ├── main.py                        ← entry point; run with `python code/main.py`
    ├── README.md                      ← setup + run instructions for evaluators
    ├── requirements.txt               ← pinned dependencies
    ├── .env.example                   ← template for env vars (no secrets)
    │
    ├── agent/                         ← core allocation logic
    │   ├── __init__.py
    │   ├── data_loader.py             ← loads all SQLite DBs + campaign briefs at startup
    │   ├── scopes.py                  ← eligible scope retrieval and cap resolution
    │   ├── metrics.py                 ← primary + secondary metric computation
    │   ├── allocator.py               ← budget allocation and ranking logic
    │   ├── ab_tests.py                ← A/B test detection and analysis
    │   ├── creatives.py               ← ad copy, CTA, video segment citations
    │   ├── rationale.py               ← templated rationale builder
    │   └── output_builder.py          ← assembles final output dict per case
    │
    ├── evaluator/                     ← per-case verdict engine
    │   ├── __init__.py
    │   ├── checks.py                  ← C1–C7 check functions
    │   └── report_writer.py           ← writes evaluation/evaluation.md
    │
    ├── utils/                         ← shared helpers
    │   ├── __init__.py
    │   ├── csv_writer.py              ← writes output.csv with correct quoting
    │   ├── json_utils.py              ← compact JSON serializer + validator
    │   └── text_parser.py             ← regex extractors for question text
    │
    └── evaluation/                    ← GENERATED — goes into code.zip
        ├── evaluation.md              ← one verdict per case_id
        └── usage_report.md            ← token + cost summary
```

---

## 3. Data Flow

```
┌─────────────────────────────────────────────────────────────────────┐
│                        python code/main.py                          │
└───────────────────────────────┬─────────────────────────────────────┘
                                │
                    ┌───────────▼───────────┐
                    │     data_loader.py     │
                    │  (runs once at start)  │
                    └───────────┬───────────┘
                                │ loads into memory
          ┌─────────────────────┼──────────────────────┐
          │                     │                      │
   ┌──────▼──────┐    ┌─────────▼──────────┐  ┌───────▼────────┐
   │  8 SQLite   │    │  30 campaign brief  │  │ marketing_     │
   │  databases  │    │  .md files          │  │ requests.csv   │
   └──────┬──────┘    └─────────┬──────────┘  └───────┬────────┘
          │                     │                      │
          └─────────────────────┼──────────────────────┘
                                │
                    ┌───────────▼───────────┐
                    │   per-case pipeline   │
                    │   (500 iterations)    │
                    └───────────┬───────────┘
                                │
          ┌─────────────────────┼──────────────────────┐
          │                     │                      │
   ┌──────▼──────┐    ┌─────────▼──────────┐  ┌───────▼────────┐
   │  scopes.py  │    │    metrics.py       │  │  ab_tests.py   │
   │             │    │                    │  │                │
   │ eligible    │    │ primary metric     │  │ detect         │
   │ scopes +    │    │ secondary metric   │  │ completed      │
   │ caps        │    │ as_of filter       │  │ comparisons    │
   └──────┬──────┘    └─────────┬──────────┘  └───────┬────────┘
          │                     │                      │
          └─────────────────────┼──────────────────────┘
                                │
                    ┌───────────▼───────────┐
                    │    allocator.py        │
                    │                       │
                    │  rank candidates      │
                    │  enforce caps         │
                    │  reconcile budget     │
                    └───────────┬───────────┘
                                │
          ┌─────────────────────┼──────────────────────┐
          │                     │                      │
   ┌──────▼──────┐    ┌─────────▼──────────┐  ┌───────▼────────┐
   │ creatives.py│    │  rationale.py       │  │output_builder  │
   │             │    │                    │  │    .py         │
   │ ad copy     │    │ plain-English      │  │ assemble all   │
   │ CTA         │    │ summary            │  │ 8 JSON fields  │
   │ video segs  │    │                    │  │                │
   └──────┬──────┘    └─────────┬──────────┘  └───────┬────────┘
          │                     │                      │
          └─────────────────────┼──────────────────────┘
                                │
                    ┌───────────▼───────────┐
                    │     csv_writer.py      │
                    │                       │
                    │  writes one row to    │
                    │  output.csv           │
                    └───────────┬───────────┘
                                │
                    ┌───────────▼───────────┐
                    │     evaluator/         │
                    │                       │
                    │  checks.py C1–C7      │
                    │  report_writer.py     │
                    │  → evaluation.md      │
                    └───────────────────────┘
```

**External dependencies:** None at runtime. No network calls. No API keys required for MVP.  
**V2 addition:** `rationale.py` can call `openai.chat.completions.create()` when `OPENAI_API_KEY` is set; falls back to templated string if not.

---

## 4. State Management

### Startup state (loaded once, shared across all 500 cases)
```python
# data_loader.py builds this dict once
state = {
    "dbs": {
        "case_scopes":    sqlite3.Connection,
        "ads":            sqlite3.Connection,
        "ad_limits":      sqlite3.Connection,
        "delivery":       sqlite3.Connection,
        "outcomes":       sqlite3.Connection,
        "secondary":      sqlite3.Connection,
        "ab_tests":       sqlite3.Connection,
        "video_segments": sqlite3.Connection,
    },
    "briefs": {
        "campaign_01": "# IKEA · Get the free wall-anchoring kit\n...",
        "campaign_02": "# Target · Sell more Apple gifts\n...",
        # ...30 total
    },
    "campaign_brand_map": {
        "campaign_01": "ikea",
        "campaign_02": "target",
        # ...
    }
}
```

### Per-case state (created fresh per iteration, discarded after row is written)
```python
case_ctx = {
    "request":      dict,         # one row from marketing_requests.csv
    "as_of":        str,          # ISO date string
    "budget":       float,
    "scopes":       list[dict],   # eligible scopes with caps
    "deliveries":   list[dict],   # delivery_id, ad_id, scope_id, spend_usd
    "candidates":   list[dict],   # (ad_id, scope_id) with computed metrics
    "allocations":  list[dict],   # final funded placements
    "comparisons":  list[dict],   # A/B test results
    "evidence":     list[dict],   # all cited source IDs
    "remaining":    float,        # budget left after allocations
}
```

No global mutable state between cases. Each case is fully independent — safe to parallelise later.

---

## 5. Error-Handling Strategy

| Situation | Handling |
|---|---|
| Case has zero eligible scopes | `allocations_json = []`, `unallocated_budget_usd = budget_usd`, rationale explains no eligible placements |
| Outcome report missing for a delivery | Mark primary status `"unavailable"`, exclude from ranking, note in rationale |
| Secondary report missing | Mark secondary status `"unavailable"`, treat same as pending — do not allocate unless no other option |
| `denominator = 0` in secondary report | Mark secondary value `null`, status `"unavailable"` |
| `outcome_value_usd` empty in CSV and not parseable from question | Log warning, set net_value = 0 for all candidates, leave budget unallocated, explain in rationale |
| SQLite query throws | Catch exception, write empty row with error rationale, continue to next case — never crash the full run |
| JSON serialization fails | Catch exception, write `[]` for the affected field, log the case_id |
| Budget arithmetic produces floating-point drift | Round all USD values to 2 decimal places; use `round(x, 2)` throughout |
| `output.csv` write fails mid-run | Write to a `.tmp` file first; rename to `output.csv` on completion |

All errors are logged to `stderr` with `case_id` prefix. The run always produces a complete 500-row CSV — no partial files.

---

## 6. Module Responsibilities

### `agent/data_loader.py`
- Opens all 8 SQLite connections with `check_same_thread=False`
- Reads all 30 campaign brief `.md` files into memory
- Builds `campaign_id → brand` map from `ads.sqlite`
- Returns the shared `state` dict

### `agent/scopes.py`
- `get_eligible_scopes(case_id, state)` → list of `{scope_id, region, max_spend_usd}`
- `get_ad_limit(scope_id, ad_id, as_of, state)` → `{blocked: bool, cap: float|None}`

### `agent/metrics.py`
- `get_deliveries(scope_ids, state)` → list of `{delivery_id, scope_id, ad_id, spend_usd}`
- `compute_primary(delivery, success_event, as_of, objective, outcome_value_usd, incentive_cost_usd, state)` → `{value, status}`
- `compute_secondary(delivery, metric, operator, limit, as_of, state)` → `{value, status, passes}`

### `agent/allocator.py`
- `rank_candidates(candidates, objective)` → sorted list
- `allocate(ranked, budget, scope_caps, ad_caps)` → `{allocations, unallocated}`

### `agent/ab_tests.py`
- `find_tests(delivery_ids, as_of, state)` → list of completed comparisons
- `build_comparison_entry(comparison_id, arms, state)` → `comparisons_json` entry

### `agent/creatives.py`
- `get_ad_detail(ad_id, state)` → `{ad_copy, cta, media_path}`
- `get_video_segments(delivery_id, as_of, state)` → list of segment metrics
- `build_creative_recommendation(ad_id, question, state)` → `creative_recommendations_json` entry

### `agent/rationale.py`
- `build_rationale(case_ctx, state)` → plain-English string
- If `OPENAI_API_KEY` set: calls GPT-4o-mini with structured context
- Else: fills a template string from `case_ctx`

### `agent/output_builder.py`
- `build_row(case_ctx)` → dict with all 8 output columns
- Validates JSON types before returning

### `evaluator/checks.py`
- `check_c1_eligible_scopes(row, state)` → `{pass, detail}`
- `check_c2_no_blocked_ads(row, state)` → `{pass, detail}`
- `check_c3_budget_balance(row, request)` → `{pass, detail}`
- `check_c4_secondary_pass(row, state)` → `{pass, detail}`
- `check_c5_metric_accuracy(row, state, request)` → `{pass, detail}`
- `check_c6_ab_test_coverage(row, state, request)` → `{pass, detail}`
- `check_c7_evidence_refs(row)` → `{pass, detail}`

### `evaluator/report_writer.py`
- `write_verdict(case_id, checks, f)` → appends one block to `evaluation.md`

### `utils/csv_writer.py`
- Opens `output.csv` with `newline=''`, `encoding='utf-8'`
- Uses `csv.writer(quoting=csv.QUOTE_ALL)`
- Writes header once, then one row per case

### `utils/json_utils.py`
- `to_json(obj)` → compact JSON string with `separators=(',', ':')`
- `validate_json_array(s)` → bool — parses and checks it's a list

### `utils/text_parser.py`
- `extract_outcome_value(question)` → float|None — regex for `\$[\d.]+\s+per`
- `extract_shared_cap(question)` → `{ad_ids, cap_usd}`|None

---

## 7. Naming Conventions and Code Style

### Python
- **Files:** `snake_case.py`
- **Functions:** `snake_case()`
- **Constants:** `UPPER_SNAKE_CASE`
- **Classes:** `PascalCase` (avoid unless genuinely needed — prefer plain dicts and functions)
- **Type hints:** Use on all public function signatures; `from __future__ import annotations`
- **Docstrings:** One-line summary on every public function
- **Line length:** 100 chars max
- **Imports:** stdlib → third-party → local; one blank line between groups
- **Formatting:** `black` compatible (4-space indent, trailing newline)

### SQL
- All queries parameterised with `?` placeholders — no f-string interpolation into SQL
- Table and column names in lowercase matching the actual schema
- Always include the `as_of` date filter in every query that uses `reported_on`

### JSON output
- Always use `json.dumps(obj, separators=(',', ':'))` — no spaces, no newlines
- `null` = Python `None` → serialises to JSON `null` ✓
- `0` = Python `0` (int) → serialises to JSON `0` ✓
- Empty list = Python `[]` → serialises to JSON `[]` ✓

---

## 8. Environment Variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DATASET_DIR` | No | `dataset/` | Path to the dataset folder (relative to repo root) |
| `OUTPUT_PATH` | No | `output.csv` | Where to write the generated CSV |
| `OPENAI_API_KEY` | No | — | Enables LLM rationale in V2; falls back to template if unset |
| `OPENAI_MODEL` | No | `gpt-4o-mini` | Which OpenAI model to use for rationale generation |
| `LOG_LEVEL` | No | `INFO` | Python logging level (`DEBUG`, `INFO`, `WARNING`) |
| `MAX_CASES` | No | `500` | Limit for dev/testing (e.g. `MAX_CASES=10` to test 10 rows) |

All set via shell or a `.env` file (never committed). The `.env.example` template ships in `code/`.

---

## 9. Scalability and Performance Notes

### Current scale (MVP)
- 500 cases × ~10 SQLite queries each = ~5 000 queries total
- Each query hits a small DB (max 4 571 rows) with simple `WHERE` clauses
- Expected runtime: **under 60 seconds** on any modern laptop, no parallelism needed

### Bottlenecks to watch
- **SQLite connection overhead:** Open all 8 connections once at startup and reuse — do not open/close per case
- **Repeated `delivery_report` scans:** Pre-load `delivery_report` into a Python dict keyed by `scope_id` at startup for O(1) lookup per case
- **LLM calls (V2):** If `OPENAI_API_KEY` is set, rate-limit to 20 req/min with `time.sleep(3)` between calls; use async batching if >100 cases need LLM rationale

### If scale increases later
- Replace SQLite with **DuckDB** — same file format, 10–100× faster on analytical queries, zero server setup
- Parallelise per-case processing with `concurrent.futures.ThreadPoolExecutor` (SQLite in WAL mode supports concurrent reads)
- Cache DB query results per `(case_id, as_of)` with an LRU dict to avoid repeated reads on re-runs

### Output file safety
- Write to `output.csv.tmp`, then `os.replace()` to `output.csv` atomically — prevents partial files on crash
- After write, re-read and validate: count rows, parse all JSON cells, check header

---

## 10. Design-to-Code Mapping

The Stitch design (project `6622033009239945549`) defines 5 screen types that map to the agent's output structure:

| Stitch Screen | Maps to in code |
|---|---|
| Campaign Allocation Workspace | `allocations_json` + `unallocated_budget_usd` + `rationale` |
| A/B Comparisons & Creatives | `comparisons_json` + `creative_recommendations_json` |
| Evaluator & Output Audit | `evaluation/evaluation.md` verdict blocks |
| Campaign Brief & Measurement Rules | `campaign_briefs/*.md` + `decision_metrics_json` |
| Creative Brief & Forecasting | `creative_recommendations_json` + V2 forecasting fields |

The design uses **Tailwind CSS** and the app name **Alloc8**. If a web viewer is built in V2, use the Stitch HTML exports directly as the front-end templates.
