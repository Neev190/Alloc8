# Product Requirements Document
## Campaign Budget Allocation Agent
**Version:** 1.0  
**Date:** 2026-12-12  
**Author:** Product Team  
**Status:** Draft

---

## 1. Problem Statement

Marketing agencies manage dozens of client campaigns simultaneously. At any given moment, a client has a fixed remaining budget, a primary metric to optimize (e.g. lowest cost per fulfilled order), and a secondary metric they cannot breach (e.g. uninstall rate must stay under 10%). The agency's planners must review performance reports, check eligibility rules, inspect creative assets, examine A/B test results, and produce a written allocation plan — all before a hard booking deadline.

Today this is done manually. A planner pulls delivery reports, reads outcome reports, cross-references ad limits, and writes a recommendation by hand. This takes hours per client, is error-prone under time pressure, and doesn't scale across 30 simultaneous campaigns. Evidence cutoffs make it worse: a report that arrives one day after the cutoff must be ignored even if the planner can see it.

**The agent solves this** by automating the full evidence-retrieval-to-allocation pipeline: given a client request, it queries the right data, applies the correct cutoff, checks every constraint, and produces a structured allocation plan with citations.

---

## 2. Target Users

### Persona 1 — The Campaign Planner (Primary)
**Name:** Priya, 29, Senior Media Planner  
**Context:** Manages 8–12 client campaigns at once. Spends 2–3 hours per booking decision pulling reports from multiple systems, checking eligibility, and writing the rationale.  
**Pain points:** Evidence cutoffs are manual and easy to miss. Secondary metric breaches get caught late. Deadline pressure causes copy-paste errors between markets.  
**Goal:** Get a complete, citable allocation plan in under 5 minutes that she can review and approve.

### Persona 2 — The Account Lead (Secondary)
**Name:** Marcus, 36, Account Director  
**Context:** Oversees the agency's client relationships. Reviews plans before they go to clients. Needs to explain decisions in client calls.  
**Pain points:** Plans arrive without audit trails. Can't quickly verify that the agent used the right evidence or respected the client's limits.  
**Goal:** See the evidence behind each recommendation in a single document so he can defend the plan in a client call without re-running the analysis.

### Persona 3 — The Challenge Evaluator (External)
**Name:** HackerRank Scorer  
**Context:** Evaluates 500 agent-generated plans against the ground truth for 30 campaigns. Checks metric accuracy, constraint compliance, JSON format, and evidence citations.  
**Pain points:** Outputs that claim wrong metric values, miss secondary limit breaches, skip budget reconciliation, or produce malformed JSON all score zero on affected signals.  
**Goal:** Every output row is machine-parseable, budget-balanced, and traceable to a specific database record.

---

## 3. Goals

### Goals
- Produce one complete allocation plan per client request, covering all 500 scored cases.
- Respect the evidence cutoff (`as_of`) strictly — no report published after the cutoff may influence the plan.
- Optimize for the stated primary metric (minimize cost-per-outcome, maximize confirmed outcomes, or maximize net value).
- Never allocate to a placement that breaches the secondary metric limit unless no confirmed alternative exists.
- Never overspend the stated budget or exceed any placement-level or ad-level spend cap.
- Cite every database record that influenced the decision in `evidence_refs_json`.
- Produce valid JSON arrays in all `_json` columns with correct status values (`confirmed`, `pending`, `unavailable`).
- Run end-to-end on all 500 cases without manual intervention.
- Include an evaluator that checks every plan against the same constraints and writes a per-case verdict.

### Non-Goals
- **No real-time ad buying.** The agent recommends; it does not execute trades on any ad platform.
- **No live API calls to ad platforms.** All evidence comes from the supplied SQLite databases.
- **No UI or dashboard.** Output is a CSV file and evaluation markdown. No web interface.
- **No multi-turn conversation with the client.** The agent processes each request in one pass.
- **No model fine-tuning.** The agent uses pre-built models or deterministic logic only.
- **No handling of requests outside the 500 scored cases.** The dataset is fixed.
- **No live budget updates.** Budget figures come from the request CSV, not a live system.

---

## 4. Core Features

### MVP — Must Have (Needed to generate a valid, scoreable output.csv)

| # | Feature | Description |
|---|---|---|
| M1 | Evidence retrieval | For each case, load eligible scopes, deliveries, outcome reports, secondary reports, ad limits, and A/B tests from the correct SQLite tables, filtered by `reported_on <= as_of`. |
| M2 | Primary metric calculation | Compute cost-per-outcome, confirmed outcome count, or net value for every eligible `(ad_id, scope_id)` pair from the retrieved records. |
| M3 | Secondary metric calculation | Compute the secondary rate (`numerator / denominator × 100`) and check it against the `secondary_operator` and `secondary_limit_pct` from the request. Mark pending when `settles_on > as_of`. |
| M4 | Ad limit and scope cap enforcement | Block any `(ad_id, scope_id)` pair where `ad_limits.max_spend_usd = 0` (effective and reported by `as_of`). Cap spend at `min(budget, scope_cap, ad_limit_cap)`. |
| M5 | Allocation selection | Select the best-performing eligible, non-blocked, secondary-passing placement(s) and allocate budget up to the caps. Respect total `budget_usd`. |
| M6 | Budget reconciliation | Compute `unallocated_budget_usd = budget_usd − sum(allocation_usd)`. This must be exact. |
| M7 | Structured JSON output | Write all eight `output.csv` columns with correct types: `[]` for empty arrays, `null` for pending values, numeric `0` for confirmed zero counts, single-line JSON in each cell. |
| M8 | Evidence citations | Populate `evidence_refs_json` with the `report_id`, `delivery_id`, `scope_id`, `limit_id`, and `comparison_id` values that informed the decision. |
| M9 | Rationale text | Write a plain-English `rationale` field explaining which placements were chosen, which were excluded, and why. |
| M10 | Full-run CSV writer | Loop all 500 cases and write `output.csv` at the repo root with the exact header from the template. |

### V2 — Should Have (Improves plan quality and evaluator signal)

| # | Feature | Description |
|---|---|---|
| V1 | A/B test analysis | Detect completed A/B tests for the case's deliveries by `as_of`. Report both arms, what changed, what was held fixed, and what the result means for the allocation in `comparisons_json`. |
| V2 | Proposed A/B test design | When the question asks for a future test or more evidence would change the decision, produce a `status: proposed` entry in `comparisons_json` with arms, varied elements, held-fixed elements, and a decision rule. |
| V3 | Creative citation | When the question references ad copy, a CTA, an image detail, or a video timestamp, cite the specific element (exact copy line, image description, or `mm:ss` timestamp) in `creative_recommendations_json`. |
| V4 | Pending report reasoning | When a secondary report is pending, explicitly state in the rationale why the pending result cannot change today's booking (e.g. the pending report settles after the decision deadline). |
| V5 | Peer/competitor benchmarking | When the question references a peer delivery (e.g. `delivery_1963`), retrieve the peer's metrics and explain why they do or don't constitute a valid benchmark for the client. |
| V6 | Per-case evaluator | For each case, check evidence retrieval correctness, metric accuracy, secondary limit compliance, budget balance, ad limit respect, A/B test usage, and creative claim validity. Write a `PASS`/`FAIL` verdict with reason to `evaluation/evaluation.md`. |

### Later — Nice to Have (Post-submission improvements)

| # | Feature | Description |
|---|---|---|
| L1 | LLM-generated rationale | Replace templated rationale text with LLM-written prose that reads naturally and addresses the specific question wording. |
| L2 | Video segment analysis | For questions about video creative, retrieve `video_segment_metrics` and cite playback drop-off or CTA click rates at specific timestamps. |
| L3 | Creative brief generation | When the request asks for a new creative, produce a written brief (scene, headline, CTA) derived from the best-performing creative elements. |
| L4 | Forecasting | For `max_confirmed_outcomes` cases that ask about projected counts (block-level projections), compute `floor(budget / historical_spend_per_outcome)` and include uncertainty bounds. |
| L5 | Shared-cap detection | Detect when two ads share a spend cap (stated in the question text) and enforce the combined limit across both allocations. |
| L6 | Token usage tracking | Log model calls, input/output tokens, and estimated cost per case to `evaluation/usage_report.md`. |
| L7 | Caching | Cache database query results per `case_id` to avoid redundant reads on re-runs. |

---

## 5. User Stories

### Evidence Retrieval
- As a **campaign planner**, I want the agent to only use reports published on or before the `as_of` date, so that my plan reflects what was actually known at decision time.
- As a **campaign planner**, I want the agent to flag a secondary metric as pending when its report hasn't settled yet, so that I know the gap before booking.
- As an **account lead**, I want every cited record identified by its database ID, so that I can verify the source independently.

### Allocation and Budget
- As a **campaign planner**, I want the agent to pick the ad+placement combination with the best primary metric among those that pass the secondary limit, so that I get the most efficient qualifying spend.
- As a **campaign planner**, I want the agent to never overspend the client's budget or exceed any placement cap, so that the booking is always financially valid.
- As a **campaign planner**, I want the unallocated budget stated explicitly, so that I know what money is left and why it wasn't spent.
- As a **campaign planner**, I want blocked placements (ad limit = $0) excluded without explanation gaps, so that I don't accidentally book an ineligible slot.

### A/B Tests
- As a **campaign planner**, I want the agent to surface any completed A/B test relevant to this case, so that I understand what the evidence already proves before proposing new tests.
- As a **campaign planner**, I want the agent to propose a specific future test with stated arms, held-fixed elements, and a decision rule, so that the client has a concrete next step.

### Creatives
- As a **campaign planner**, I want the agent to cite the specific line of copy, image element, or video timestamp that informed a creative recommendation, so that the production team knows exactly what to change.
- As an **account lead**, I want the agent to explain why a peer ad's performance is or isn't a valid benchmark, so that I don't misrepresent competitor data to the client.

### Output Quality
- As a **challenge evaluator**, I want every `_json` cell to be a valid JSON array, so that my parser doesn't fail on malformed output.
- As a **challenge evaluator**, I want `sum(allocation_usd) + unallocated_budget_usd` to equal `budget_usd` exactly for every row, so that budget reconciliation checks pass.
- As a **challenge evaluator**, I want pending values represented as JSON `null` (not the string `"null"`), so that type checks pass.

---

## 6. Key User Flows

### Flow 1 — Standard Allocation (cost_per_outcome, both metrics confirmed)

```
1. Read case row from marketing_requests.csv
   → extract: case_id, campaign_id, as_of, budget_usd, objective,
              success_event, secondary_metric, secondary_operator, secondary_limit_pct

2. Load campaign brief
   → read dataset/campaign_briefs/<brand>.md
   → extract: qualifying outcome definition, measurement rules

3. Get eligible scopes
   → query case_scopes WHERE case_id = ? AND eligible = 1
   → note max_spend_usd cap per scope (NULL = no cap)

4. Get deliveries
   → query delivery_report WHERE scope_id IN (eligible scope IDs)
   → group by (ad_id, scope_id) → get spend_usd per delivery

5. Filter ad limits
   → query ad_limits WHERE scope_id IN (...) AND effective_on <= as_of AND reported_on <= as_of
   → mark (ad_id, scope_id) as BLOCKED if max_spend_usd = 0
   → record cap if max_spend_usd > 0

6. Compute primary metric per (ad_id, scope_id)
   → query outcome_reports WHERE delivery_id IN (...) AND event = success_event
     AND reported_on <= as_of
   → if count IS NULL AND settles_on > as_of → status = "pending"
   → if count IS NOT NULL → status = "confirmed"; compute metric value

7. Compute secondary metric per (ad_id, scope_id)
   → query secondary_reports WHERE delivery_id IN (...) AND metric = secondary_metric
     AND reported_on <= as_of
   → if numerator IS NULL AND settles_on > as_of → status = "pending"
   → else compute rate = numerator / denominator × 100
   → check: passes = (rate operator limit)

8. Rank candidates
   → exclude BLOCKED entries
   → exclude entries where secondary status = "confirmed" AND passes = false
   → sort remaining by primary metric (ascending for cost_per_outcome)

9. Allocate budget
   → iterate ranked candidates
   → for each: effective_cap = min(remaining_budget, scope_max_spend, ad_limit_cap)
   → allocate effective_cap; deduct from remaining_budget
   → stop when budget exhausted or no more candidates

10. Build output row
    → allocations_json: [{ad_variant_id, scope, allocation_usd}, ...]
    → unallocated_budget_usd: remaining_budget
    → decision_metrics_json: all candidates with primary + secondary values and status
    → creative_recommendations_json: [] (unless question asks for creative input)
    → comparisons_json: [] (unless A/B test found or proposed)
    → evidence_refs_json: all report_ids, delivery_ids, scope_ids used
    → rationale: plain-English summary

11. Write row to output.csv
```

### Flow 2 — Pending Secondary Report

```
Steps 1–7 same as Flow 1.

7b. For the best primary-metric candidate:
    → secondary status = "pending"
    → check: is there a confirmed alternative that also passes secondary?
      YES → allocate to the confirmed-passing alternative; note in rationale
             that the pending candidate was set aside
      NO  → allocate to the pending candidate; note in rationale that
             secondary hasn't settled and state when it is expected

8–11 same as Flow 1.
```

### Flow 3 — A/B Test Present

```
Steps 1–6 same as Flow 1.

6b. Check for completed A/B tests
    → query ab_tests WHERE delivery_id IN (case's delivery IDs)
      AND reported_on <= as_of
    → group by comparison_id → get both arms

6c. For each comparison_id found:
    → retrieve outcome and secondary metrics for each arm's delivery_id
    → build comparisons_json entry:
       status: "analyzed"
       arms: [arm_01, arm_02]
       varied: [changed_element text]
       held_fixed: [held_fixed text]
       finding: "Arm X achieved Y on primary at Z on secondary (passes/fails limit)"

6d. Use the A/B result to inform allocation:
    → prefer the winning arm if it passes secondary
    → if winner fails secondary, allocate to the passing arm and note the trade-off

Steps 7–11 same as Flow 1 (comparisons_json now populated).
```

### Flow 4 — net_value Objective

```
Steps 1–5 same as Flow 1.

6. Parse outcome_value_usd
   → check marketing_requests.csv column first
   → if empty, extract dollar amount from question text (regex: \$\d+(\.\d+)? per)

7. Compute net value per (ad_id, scope_id)
   → net_value = (count × outcome_value_usd) − (count × incentive_cost_usd) − spend_usd
   → where incentive_cost_usd comes from the request row (default 0)

8. Rank by net_value descending; allocate the single best option up to its cap
   → if net_value ≤ 0 for all candidates → allocate nothing; explain in rationale

Steps 9–11 same as Flow 1.
```

### Flow 5 — Evaluator Run

```
1. Load output.csv row for case_id
2. Load ground-truth data (same DB queries, same as_of filter)
3. Run checks:
   C1: All allocation scope_ids are in eligible scopes for the case
   C2: No allocation uses an ad blocked by ad_limits (max_spend_usd=0)
   C3: sum(allocation_usd) + unallocated_budget_usd == budget_usd (±$0.01)
   C4: Every allocated (ad_id, scope_id) has a confirmed secondary metric that passes
       (or the rationale explicitly addresses the pending status)
   C5: Primary metric values in decision_metrics_json match recomputed values
   C6: If a completed A/B test exists for the case, comparisons_json is non-empty
   C7: evidence_refs_json contains at least the delivery_ids for allocated placements
4. Verdict: PASS if all checks pass, FAIL with list of failed checks otherwise
5. Append to evaluation/evaluation.md:
   ## case_id
   Verdict: PASS | FAIL
   Checks: C1 ✓, C2 ✓, C3 ✗ (sum=$163, unallocated=$12, budget=$180) ...
```

---

## 7. Success Metrics

### Correctness (Output file score — 30% of total)
| Metric | Target |
|---|---|
| Budget reconciliation accuracy | 100% of rows: `sum(allocations) + unallocated = budget` |
| Secondary limit compliance | ≥ 95% of allocated placements pass their secondary metric |
| Eligible-only allocations | 100% of allocations use `eligible=1` scopes |
| Blocked ad exclusion | 0 allocations to `ad_limits.max_spend_usd=0` entries |
| JSON parse success rate | 100% of `_json` cells parse as valid JSON arrays |
| `as_of` cutoff respect | 0 records with `reported_on > as_of` used in any plan |

### Completeness
| Metric | Target |
|---|---|
| Row coverage | Exactly 500 rows in output.csv, one per scored case_id |
| Non-empty `evidence_refs_json` | 100% of rows have at least one cited source |
| Non-empty `rationale` | 100% of rows have a non-empty rationale string |

### Code quality (Code ZIP score — 30% of total)
| Metric | Target |
|---|---|
| Evaluator coverage | One verdict per scored case_id in `evaluation/evaluation.md` |
| Usage report present | `evaluation/usage_report.md` exists with model/token/cost data |
| Reproducibility | `python code/main.py` regenerates `output.csv` from scratch |

### Evaluator signal (from internal checks)
| Metric | Target |
|---|---|
| Evaluator PASS rate | ≥ 80% of cases receive PASS verdict |
| A/B test detection rate | ≥ 90% of cases with completed tests include an `analyzed` comparison |

---

## 8. Risks, Assumptions, and Open Questions

### Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| `outcome_value_usd` only in question text for some net_value cases | High | High | Parse dollar amounts from question text with regex as fallback |
| Multiple deliveries per (ad_id, scope_id) produce conflicting reports | Medium | High | Aggregate or use the settled report; document choice in rationale |
| Shared spend caps stated only in question text | Medium | High | Parse shared cap values from question text; apply combined limit |
| `secondary_operator` is `>=` (success floor) not `<=` (error ceiling) | Medium | High | Use operator field from request row, do not hardcode direction |
| Peer ads in delivery data mistaken for client ads | Low | High | Filter `ads.ad_source = 'campaign'` before allocation; peers for benchmarking only |
| No API key available for LLM-generated rationale | High | Low (MVP) | Use templated rationale for MVP; plug in LLM in V2 |
| JSON serialization produces double-escaped strings in CSV | Medium | Medium | Use Python `csv.writer` with `quoting=csv.QUOTE_ALL`; validate after write |

### Assumptions

- `ad_variant_id` in the output equals `ad_id` in `ads.sqlite`. (Confirmed from sample output.)
- All 500 scored cases have at least one `eligible=1` scope in `case_scopes`. (Verified: 0 missing.)
- `delivery_report.spend_usd` is the authoritative spend figure for cost-per-outcome calculations.
- When `case_scopes.max_spend_usd` is NULL, there is no scope-level cap (only check `ad_limits`).
- When `outcome_reports.settles_on` is NULL, the report is already settled (not pending).
- `ad_limits.effective_on <= as_of AND reported_on <= as_of` are both required to apply a limit.
- For `net_value`, `unallocated_budget_usd` is calculated from rollout allocations only — the cost of a proposed test does not reduce it.
- Campaign brief files map to campaigns via brand name: `ads.brand` → lowercase → `.md` filename.

### Open Questions

| # | Question | Owner | Impact if wrong |
|---|---|---|---|
| OQ1 | For `net_value` cases where `outcome_value_usd` is empty in the CSV, is the value always parseable from the question text? | Confirm against full dataset | Could produce wrong net value for 52 cases |
| OQ2 | When multiple outcome reports exist for the same delivery + event (different `reported_on` dates), should we use the most recent one before `as_of` or aggregate? | Review sample cases | Affects metric accuracy |
| OQ3 | For cases with `budget_usd = 0`, should `allocations_json` be `[]` and `unallocated_budget_usd` be `0`? | Check sample case_34 | Affects 1 known case |
| OQ4 | When a scope cap equals the ad limit for the same placement, do we apply the minimum or treat them independently? | Review ad_limits logic | Minor budget rounding risk |
| OQ5 | Does the evaluator need to check `creative_recommendations_json` for factual accuracy, or just structural validity? | Confirm scoring rubric | Affects evaluator depth |

---

## 9. Constraints

- **Language:** Python 3.11 (available in environment)
- **Dependencies:** `sqlite3` (stdlib), `csv` (stdlib), `json` (stdlib), `re` (stdlib), `pathlib` (stdlib). Optional: `openai` v2.24.0 (installed) for LLM rationale in V2.
- **Data location:** All inputs under `dataset/`. Do not modify dataset files.
- **Output location:** `output.csv` at repo root. Evaluation files at `code/evaluation/`.
- **Runtime:** Must complete all 500 cases in a reasonable time (target: under 10 minutes on a single machine without GPU).
- **Secrets:** No API keys in source files. Use environment variables.
- **Git:** `output.csv`, `code.zip`, `chat_transcript.zip`, `log.txt` must not be committed.

---

## 10. Delivery Checklist

| Artifact | Location | Required for submission |
|---|---|---|
| `code/main.py` | Repo | ✅ Yes |
| `output.csv` | Repo root | ✅ Yes |
| `evaluation/evaluation.md` | `code/evaluation/` | ✅ Yes |
| `evaluation/usage_report.md` | `code/evaluation/` | ✅ Yes |
| `code/README.md` | `code/` | ✅ Yes (in code.zip) |
| `log.txt` | Repo root | ✅ Yes (in chat_transcript.zip) |
| `agent-trace.zip` | Repo root | ✅ Yes (in chat_transcript.zip) |
| `code.zip` | Repo root | ✅ Yes (upload) |
| `chat_transcript.zip` | Repo root | ✅ Yes (upload) |
