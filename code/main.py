"""
Alloc8 — Campaign Budget Allocation Agent
Entry point: python code/main.py [options]

Reads marketing_requests.csv, runs the allocation pipeline for every case,
writes output.csv atomically, and runs the C0–C7 evaluator to produce
code/evaluation/evaluation.md and code/evaluation/usage_report.md.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

# Allow imports from code/ subdirectories regardless of CWD
CODE_DIR = Path(__file__).resolve().parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.ab_tests import build_comparison_entry, build_proposed_test_entry, find_tests
from agent.allocator import allocate, rank_candidates
from agent.benchmarks import get_peer_benchmarks
from agent.creatives import (
    build_creative_brief,
    build_creative_recommendation,
    get_video_segments,
)
from agent.data_loader import _load_requests, build_state, close_state
from agent.metrics import compute_primary, compute_secondary
from agent.output_builder import build_row
from agent.rationale import build_rationale, init_usage_tracker
from agent.scopes import effective_cap, get_ad_limit, get_eligible_scopes
from evaluator.checks import (
    check_c0_valid_json,
    check_c1_eligible_scopes,
    check_c2_no_blocked_ads,
    check_c3_budget_balance,
    check_c4_secondary_pass,
    check_c5_metric_accuracy,
    check_c6_ab_test_coverage,
    check_c7_evidence_refs,
)
from evaluator.report_writer import EvaluationReportWriter
from utils.csv_writer import CsvOutputWriter
from utils.text_parser import (
    extract_ad_outcome_values,
    extract_incentive_cost,
    extract_min_outcomes,
    extract_outcome_value,
    extract_shared_cap,
    is_reservation_mode,
    wants_net_value_per_spend,
    wants_proposed_test,
)

log = logging.getLogger("alloc8")


def process_case(
    req: dict[str, str],
    state: dict[str, Any],
    usage_tracker: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Run the full allocation pipeline for one case.
    Returns (output_row_dict, evaluator_checks_list).
    """
    case_id = req["case_id"]
    as_of = req["as_of"]
    budget = float(req.get("budget_usd") or 0)
    objective = req.get("objective", "cost_per_outcome")
    success_event = req.get("success_event", "")
    secondary_metric = req.get("secondary_metric", "")
    secondary_operator = req.get("secondary_operator", "<=")
    secondary_limit = float(req.get("secondary_limit_pct") or 0)
    question = req.get("question", "")

    outcome_value_csv = req.get("outcome_value_usd", "")
    outcome_value = float(outcome_value_csv) if outcome_value_csv else None
    incentive_cost_csv = req.get("incentive_cost_usd", "")
    incentive_cost = float(incentive_cost_csv) if incentive_cost_csv else 0.0

    ad_outcome_values = extract_ad_outcome_values(question)
    if outcome_value is None and not ad_outcome_values:
        outcome_value = extract_outcome_value(question)
    if incentive_cost == 0.0:
        incentive_cost = extract_incentive_cost(question)

    min_outcomes = extract_min_outcomes(question)
    shared_cap = extract_shared_cap(question, as_of=as_of)
    reservation_mode = is_reservation_mode(question) and objective == "net_value"
    rank_by_efficiency = wants_net_value_per_spend(question) and objective == "net_value"

    # Step 1: eligible scopes
    scopes = get_eligible_scopes(case_id, state)
    if not scopes:
        log.warning("%s: no eligible scopes", case_id)

    # Steps 2–4: build candidates
    candidates: list[dict[str, Any]] = []
    all_delivery_ids: list[str] = []
    evidence: list[dict[str, str]] = [
        {"source_id": case_id, "detail": f"${budget:.2f} budget, as_of={as_of}, objective={objective}"}
    ]

    for scope in scopes:
        scope_id = scope["scope_id"]
        scope_cap = scope.get("max_spend_usd")
        scope_blocked = bool(scope.get("scope_blocked", False))
        evidence.append(
            {"source_id": scope_id, "detail": f"{scope.get('region', '?')} scope cap=${scope_cap}"}
        )

        deliveries = state["deliveries_by_scope"].get(scope_id, [])
        for delivery in deliveries:
            ad_id = delivery["ad_id"]
            delivery_id = delivery["delivery_id"]
            all_delivery_ids.append(delivery_id)

            ad_info = state["ads"].get(ad_id, {})
            if ad_info.get("ad_source") != "campaign":
                continue

            limit_info = get_ad_limit(scope_id, ad_id, as_of, state)
            if limit_info["limit_id"]:
                evidence.append(
                    {
                        "source_id": limit_info["limit_id"],
                        "detail": limit_info.get("reason") or "ad limit",
                    }
                )

            # Determine outcome value: per-ad question override -> ad_limits signed contribution -> CSV/global
            ad_ov = ad_outcome_values.get(ad_id) if ad_outcome_values else None
            if ad_ov is None and limit_info.get("signed_contribution_usd") is not None:
                ad_ov = limit_info["signed_contribution_usd"]

            ad_limit_cap = limit_info["cap_usd"]
            reservation_price: float | None = None
            if reservation_mode:
                reservation_price = (
                    float(ad_limit_cap)
                    if ad_limit_cap is not None
                    else float(scope_cap)
                    if scope_cap is not None and scope_cap > 0
                    else budget
                )

            prim = compute_primary(
                delivery,
                success_event,
                as_of,
                objective,
                outcome_value,
                incentive_cost,
                state,
                ad_outcome_value=ad_ov,
                reservation_price_usd=reservation_price,
            )
            sec = compute_secondary(
                delivery,
                secondary_metric,
                secondary_operator,
                secondary_limit,
                as_of,
                state,
            )

            if prim.get("report_id"):
                evidence.append(
                    {"source_id": prim["report_id"], "detail": f"{ad_id} primary outcome report"}
                )
            if sec.get("report_id"):
                evidence.append(
                    {"source_id": sec["report_id"], "detail": f"{ad_id} secondary metric report"}
                )

            s_cap = scope_cap if (scope_cap is not None and scope_cap > 0) else None

            candidates.append(
                {
                    "ad_id": ad_id,
                    "scope_id": scope_id,
                    "delivery_id": delivery_id,
                    "spend_usd": delivery["spend_usd"],
                    "primary": prim,
                    "secondary": sec,
                    "blocked": limit_info["blocked"],
                    "scope_blocked": scope_blocked,
                    "scope_cap": s_cap,
                    "ad_limit_cap": ad_limit_cap,
                    "effective_cap": effective_cap(budget, s_cap, ad_limit_cap),
                }
            )

    # Step 5: rank and allocate (with combined shared cap and reservation mode)
    ranked = rank_candidates(
        candidates,
        objective,
        rank_by_efficiency=rank_by_efficiency,
    )
    alloc_result = allocate(
        ranked,
        budget,
        min_outcomes=min_outcomes,
        shared_cap=shared_cap,
        reservation_mode=reservation_mode,
    )
    allocations = alloc_result["allocations"]
    unallocated = alloc_result["unallocated"]

    # Step 6: A/B tests (analyzed + proposed when requested)
    tests = find_tests(all_delivery_ids, as_of, state)
    comparisons: list[dict[str, Any]] = []
    for test in tests:
        entry = build_comparison_entry(
            test,
            success_event,
            secondary_metric,
            secondary_operator,
            secondary_limit,
            as_of,
            state,
            objective=objective,
            outcome_value_usd=outcome_value,
            incentive_cost_usd=incentive_cost,
        )
        if entry:
            comparisons.append(entry)
            evidence.append(
                {"source_id": test["comparison_id"], "detail": "A/B test comparison"}
            )

    if wants_proposed_test(question):
        comparisons.append(
            build_proposed_test_entry(
                req,
                allocations,
                unallocated,
                state,
                delivery_ids=all_delivery_ids,
            )
        )

    # Step 6b: peer benchmarks (context only; never funded)
    peer_benchmarks = get_peer_benchmarks(
        question, as_of, success_event, secondary_metric, state
    )
    for pb in peer_benchmarks:
        evidence.append({"source_id": pb["delivery_id"], "detail": pb["note"]})
        if pb.get("outcome_report_id"):
            evidence.append(
                {
                    "source_id": pb["outcome_report_id"],
                    "detail": f"peer {pb['brand']} outcome report",
                }
            )
        if pb.get("secondary_report_id"):
            evidence.append(
                {
                    "source_id": pb["secondary_report_id"],
                    "detail": f"peer {pb['brand']} secondary report",
                }
            )

    # Step 7: creative recommendations & new creative briefs
    creative_recs: list[dict[str, Any]] = []
    q_lower = question.lower()
    needs_creative = any(
        kw in q_lower
        for kw in (
            "video", "copy", "cta", "caption", "opening", "scene", "timestamp",
            "image", "creative", "wording", "button", "headline", "peer",
        )
    )
    if needs_creative and allocations:
        for alloc in allocations[:2]:
            ad_id = alloc["ad_variant_id"]
            scope_id = alloc["scope"]["scope_id"]
            delivery = next(
                (
                    d
                    for d in state["deliveries_by_scope"].get(scope_id, [])
                    if d["ad_id"] == ad_id
                ),
                None,
            )
            best_seg = None
            if delivery:
                segs = get_video_segments(delivery["delivery_id"], as_of, state)
                if segs:
                    best_seg = max(segs, key=lambda s: s.get("cta_clicks", 0) or 0)
                    evidence.append(
                        {
                            "source_id": best_seg["segment_report_id"],
                            "detail": "video segment with highest CTA clicks",
                        }
                    )
            rec = build_creative_recommendation(ad_id, question, best_seg, state)
            if rec:
                creative_recs.append(rec)

    brief_rec = build_creative_brief(allocations, question, peer_benchmarks, state)
    if brief_rec:
        creative_recs.append(brief_rec)

    # Step 8: rationale
    case_ctx: dict[str, Any] = {
        "request": req,
        "allocations": allocations,
        "unallocated": unallocated,
        "candidates": candidates,
        "comparisons": comparisons,
        "creative_recommendations": creative_recs,
        "peer_benchmarks": peer_benchmarks,
        "evidence": evidence,
        "shared_cap": shared_cap,
        "rank_by_efficiency": rank_by_efficiency,
    }
    rationale = build_rationale(case_ctx, state, usage_tracker=usage_tracker)
    case_ctx["rationale"] = rationale

    # Step 9: assemble output row
    output_row = build_row(case_ctx, state)

    # Step 10: evaluator checks C0–C7
    checks = [
        check_c0_valid_json(output_row),
        check_c1_eligible_scopes(output_row, case_id, state),
        check_c2_no_blocked_ads(output_row, case_id, as_of, state, question=question),
        check_c3_budget_balance(output_row, budget),
        check_c4_secondary_pass(
            output_row, as_of, secondary_metric, secondary_operator, secondary_limit, state
        ),
        check_c5_metric_accuracy(
            output_row,
            as_of,
            success_event,
            objective,
            state,
            outcome_value_usd=outcome_value,
            incentive_cost_usd=incentive_cost,
            ad_outcome_values=ad_outcome_values,
        ),
        check_c6_ab_test_coverage(output_row, case_id, as_of, state),
        check_c7_evidence_refs(output_row, as_of=as_of, state=state),
    ]

    return output_row, checks


def write_usage_report(
    elapsed: float,
    case_count: int,
    path: str | Path,
    usage_tracker: dict[str, Any] | None = None,
) -> None:
    """Write token usage and cost report atomically."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_suffix(out_path.suffix + ".tmp")

    tracker = usage_tracker or init_usage_tracker()
    calls = tracker["calls"]
    in_tok = tracker["input_tokens"]
    out_tok = tracker["output_tokens"]
    tot_tok = in_tok + out_tok
    cost = tracker["estimated_cost_usd"]
    avg_tok = tot_tok / max(case_count, 1)
    avg_cost = cost / max(case_count, 1)

    lines = [
        "# Token Usage and Cost Report\n\n",
        f"**Run date:** {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n\n",
        "## Model Configuration\n\n",
    ]
    if calls > 0:
        lines.extend(
            [
                f"- Provider: {tracker['provider']}\n",
                f"- Model: {tracker['model']}\n",
                f"- Model calls: {calls}\n",
                f"- Fallback errors: {tracker['errors']}\n",
                f"- Input tokens: {in_tok:,}\n",
                f"- Output tokens: {out_tok:,}\n",
                f"- Total tokens: {tot_tok:,}\n",
                f"- Average tokens per request: {avg_tok:.1f}\n",
                f"- Estimated total cost: ${cost:.6f}\n",
                f"- Estimated cost per request: ${avg_cost:.6f}\n\n",
            ]
        )
    else:
        lines.extend(
            [
                "- Provider: None (deterministic mode — no LLM calls)\n",
                "- Model calls: 0\n",
                "- Input tokens: 0\n",
                "- Output tokens: 0\n",
                "- Total tokens: 0\n",
                "- Average tokens per request: 0.0\n",
                "- Estimated total cost: $0.00\n",
                "- Estimated cost per request: $0.00\n\n",
            ]
        )

    lines.extend(
        [
            "## Run Statistics\n\n",
            f"- Cases processed: {case_count}\n",
            f"- Total elapsed: {elapsed:.2f}s\n",
            f"- Average per case: {elapsed / max(case_count, 1) * 1000:.1f}ms\n\n",
            "## Notes\n\n",
            "In deterministic (no-LLM) mode, all allocation logic runs in pure Python "
            "against read-only SQLite databases. Zero API tokens consumed. "
            "Set `OPENAI_API_KEY` to enable LLM-generated rationales with automatic "
            "template fallback and per-call token tracking.\n",
        ]
    )

    tmp_path.write_text("".join(lines), encoding="utf-8")
    os.replace(tmp_path, out_path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="alloc8",
        description="Alloc8 — deterministic campaign budget allocation agent and evaluator.",
    )
    parser.add_argument(
        "--dataset-dir",
        default=os.environ.get("DATASET_DIR", str(REPO_ROOT / "dataset")),
        help="Path to dataset directory containing SQLite DBs and campaign_briefs/.",
    )
    parser.add_argument(
        "--requests",
        default=None,
        help="Path to requests CSV (defaults to <dataset-dir>/marketing_requests.csv).",
    )
    parser.add_argument(
        "--output",
        default=os.environ.get("OUTPUT_PATH", str(REPO_ROOT / "output.csv")),
        help="Destination path for output CSV.",
    )
    parser.add_argument(
        "--eval-output",
        default=str(CODE_DIR / "evaluation" / "evaluation.md"),
        help="Destination path for evaluation markdown report.",
    )
    parser.add_argument(
        "--usage-output",
        default=str(CODE_DIR / "evaluation" / "usage_report.md"),
        help="Destination path for token usage report.",
    )
    parser.add_argument(
        "--max-cases",
        type=int,
        default=int(os.environ.get("MAX_CASES", "0")) or None,
        help="Optional limit on number of cases to process.",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("LOG_LEVEL", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=getattr(logging, args.log_level),
        format="%(levelname)s [%(name)s] %(message)s",
        stream=sys.stderr,
    )

    dataset_dir = Path(args.dataset_dir)
    requests_path = Path(args.requests) if args.requests else dataset_dir / "marketing_requests.csv"

    log.info("Loading data from %s…", dataset_dir)
    t0 = time.perf_counter()
    state = build_state(repo_root=REPO_ROOT, dataset_dir=dataset_dir)
    usage_tracker = init_usage_tracker()
    errors = 0
    rows_written = 0
    pass_count = 0
    fail_count = 0

    try:
        requests = _load_requests(requests_path)
        if args.max_cases is not None and args.max_cases < len(requests):
            log.info("Limiting run to first %d of %d cases", args.max_cases, len(requests))
            requests = requests[: args.max_cases]

        log.info("Processing %d cases…", len(requests))
        with CsvOutputWriter(args.output) as csv_writer, EvaluationReportWriter(
            args.eval_output
        ) as eval_writer:
            for i, req in enumerate(requests, 1):
                case_id = req.get("case_id", f"row_{i}")
                try:
                    output_row, checks = process_case(req, state, usage_tracker=usage_tracker)
                    csv_writer.write_row(output_row)
                    eval_writer.write_verdict(case_id, checks)
                except Exception as exc:
                    log.error("%s: unexpected error — %s", case_id, exc, exc_info=True)
                    errors += 1
                    empty_row = {
                        "case_id": case_id,
                        "allocations_json": "[]",
                        "unallocated_budget_usd": req.get("budget_usd", 0),
                        "decision_metrics_json": "[]",
                        "creative_recommendations_json": "[]",
                        "comparisons_json": "[]",
                        "evidence_refs_json": "[]",
                        "rationale": f"Error processing case: {exc}",
                    }
                    csv_writer.write_row(empty_row)
                    eval_writer.write_verdict(
                        case_id, [{"check": "ERROR", "pass": False, "detail": str(exc)}]
                    )

                if i % 100 == 0:
                    log.info("  %d/%d cases done…", i, len(requests))

            rows_written = csv_writer.rows_written
            pass_count = eval_writer.pass_count
            fail_count = eval_writer.fail_count
    finally:
        close_state(state)

    elapsed = time.perf_counter() - t0
    write_usage_report(elapsed, rows_written, args.usage_output, usage_tracker=usage_tracker)

    log.info(
        "Done. %d rows written to %s in %.2fs. Evaluator: %d PASS / %d FAIL. Errors: %d.",
        rows_written,
        args.output,
        elapsed,
        pass_count,
        fail_count,
        errors,
    )
    return 1 if errors > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
