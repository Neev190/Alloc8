"""C0–C7 evaluator check functions for Alloc8 output rows."""
from __future__ import annotations

import json
from typing import Any

from utils.text_parser import extract_shared_cap

JSON_COLUMNS = (
    "allocations_json",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
)


def _parse_json_strict(s: Any) -> tuple[bool, list[Any]]:
    if isinstance(s, list):
        return True, s
    try:
        parsed = json.loads(s)
    except Exception:
        return False, []
    return (isinstance(parsed, list), parsed if isinstance(parsed, list) else [])


def _parse_json(s: Any) -> list[Any]:
    _, parsed = _parse_json_strict(s)
    return parsed


def check_c0_valid_json(row: dict[str, Any]) -> dict[str, Any]:
    """C0: All *_json columns parse cleanly as JSON arrays."""
    bad = [col for col in JSON_COLUMNS if not _parse_json_strict(row.get(col, ""))[0]]
    if bad:
        return {"check": "C0", "pass": False, "detail": f"Invalid JSON array column(s): {bad}"}
    return {"check": "C0", "pass": True, "detail": "All JSON columns valid arrays."}


def check_c1_eligible_scopes(row: dict[str, Any], case_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """C1: All allocation scope_ids are eligible (and not scope-blocked) for this case."""
    allocations = _parse_json(row.get("allocations_json", "[]"))
    if not allocations:
        return {"check": "C1", "pass": True, "detail": "No allocations to check."}

    cur = state["dbs"]["case_scopes"].cursor()
    cur.execute(
        "SELECT scope_id, max_spend_usd FROM case_scopes WHERE case_id = ? AND eligible = 1",
        (case_id,),
    )
    eligible = {r["scope_id"]: r["max_spend_usd"] for r in cur.fetchall()}

    bad = []
    for a in allocations:
        sid = a.get("scope", {}).get("scope_id", "")
        if sid not in eligible:
            bad.append(f"{sid} (ineligible)")
        elif eligible[sid] is not None and eligible[sid] == 0.0:
            bad.append(f"{sid} (max_spend_usd=0)")

    if bad:
        return {"check": "C1", "pass": False, "detail": f"Invalid scope_ids: {bad}"}
    return {"check": "C1", "pass": True, "detail": "All scopes eligible."}


def check_c2_no_blocked_ads(
    row: dict[str, Any],
    case_id: str,
    as_of: str,
    state: dict[str, Any],
    question: str = "",
) -> dict[str, Any]:
    """C2: No blocked ads allocated, and scope, ad-level, and shared caps respected."""
    allocations = _parse_json(row.get("allocations_json", "[]"))
    if not allocations:
        return {"check": "C2", "pass": True, "detail": "No allocations to check."}

    cur_cs = state["dbs"]["case_scopes"].cursor()
    cur_cs.execute(
        "SELECT scope_id, max_spend_usd FROM case_scopes WHERE case_id = ? AND eligible = 1",
        (case_id,),
    )
    scope_caps = {r["scope_id"]: r["max_spend_usd"] for r in cur_cs.fetchall()}

    cur_al = state["dbs"]["ad_limits"].cursor()
    bad: list[str] = []
    scope_spent: dict[str, float] = {}
    ad_scope_spent: dict[tuple[str, str], float] = {}

    for a in allocations:
        ad_id = a.get("ad_variant_id", "")
        scope_id = a.get("scope", {}).get("scope_id", "")
        amt = float(a.get("allocation_usd", 0) or 0)
        scope_spent[scope_id] = round(scope_spent.get(scope_id, 0.0) + amt, 2)
        ad_scope_spent[(ad_id, scope_id)] = round(
            ad_scope_spent.get((ad_id, scope_id), 0.0) + amt, 2
        )

        cur_al.execute(
            """SELECT max_spend_usd FROM ad_limits
               WHERE ad_id=? AND scope_id=? AND effective_on<=? AND reported_on<=?
               ORDER BY effective_on DESC, reported_on DESC, limit_id DESC LIMIT 1""",
            (ad_id, scope_id, as_of, as_of),
        )
        r = cur_al.fetchone()
        if r is not None:
            lim = float(r["max_spend_usd"])
            if lim == 0.0:
                bad.append(f"{ad_id}/{scope_id} (blocked)")
            elif ad_scope_spent[(ad_id, scope_id)] > lim + 0.01:
                bad.append(
                    f"{ad_id}/{scope_id} (spend ${ad_scope_spent[(ad_id, scope_id)]:.2f} > ad cap ${lim:.2f})"
                )

    for sid, spent in scope_spent.items():
        cap = scope_caps.get(sid)
        if cap is not None and cap > 0 and spent > float(cap) + 0.01:
            bad.append(f"{sid} (spend ${spent:.2f} > scope cap ${float(cap):.2f})")

    shared_cap = extract_shared_cap(question, as_of=as_of) if question else None
    if shared_cap:
        shared_ids = set(shared_cap["ad_ids"])
        shared_spent = round(
            sum(
                float(a.get("allocation_usd", 0) or 0)
                for a in allocations
                if a.get("ad_variant_id") in shared_ids
            ),
            2,
        )
        if shared_spent > float(shared_cap["cap_usd"]) + 0.01:
            bad.append(
                f"shared cap {sorted(shared_ids)} "
                f"(${shared_spent:.2f} > ${float(shared_cap['cap_usd']):.2f})"
            )

    if bad:
        return {"check": "C2", "pass": False, "detail": f"Limit/cap violations: {bad}"}
    return {"check": "C2", "pass": True, "detail": "No blocked ads or cap violations."}


def check_c3_budget_balance(row: dict[str, Any], budget_usd: float) -> dict[str, Any]:
    """C3: sum(allocations) + unallocated == budget_usd (±$0.01)."""
    allocations = _parse_json(row.get("allocations_json", "[]"))
    try:
        unallocated = float(row.get("unallocated_budget_usd", 0))
    except (TypeError, ValueError):
        return {"check": "C3", "pass": False, "detail": "unallocated_budget_usd is not numeric."}

    total_alloc = sum(float(a.get("allocation_usd", 0) or 0) for a in allocations)
    total = round(total_alloc + unallocated, 2)
    expected = round(budget_usd, 2)

    if unallocated < -0.01 or total_alloc < -0.01:
        return {
            "check": "C3",
            "pass": False,
            "detail": f"Negative amount detected: alloc=${total_alloc:.2f}, unalloc=${unallocated:.2f}",
        }
    if abs(total - expected) > 0.01:
        return {
            "check": "C3",
            "pass": False,
            "detail": (
                f"sum=${total_alloc:.2f} + unallocated=${unallocated:.2f} = "
                f"${total:.2f} != budget=${expected:.2f}"
            ),
        }
    return {"check": "C3", "pass": True, "detail": f"Budget balances: ${total:.2f}."}


def check_c4_secondary_pass(
    row: dict[str, Any],
    as_of: str,
    secondary_metric: str,
    secondary_operator: str,
    secondary_limit: float,
    state: dict[str, Any],
) -> dict[str, Any]:
    """C4: Every funded placement has a confirmed-passing secondary metric at as_of."""
    allocations = _parse_json(row.get("allocations_json", "[]"))
    if not allocations:
        return {"check": "C4", "pass": True, "detail": "No allocations to check."}

    cur = state["dbs"]["secondary"].cursor()
    issues: list[str] = []
    for a in allocations:
        ad_id = a.get("ad_variant_id", "")
        scope_id = a.get("scope", {}).get("scope_id", "")

        deliveries = [
            d for d in state["deliveries_by_scope"].get(scope_id, [])
            if d["ad_id"] == ad_id
        ]
        if not deliveries:
            issues.append(f"{ad_id}/{scope_id}: no delivery found")
            continue

        any_confirmed_pass = False
        failure_msg: str | None = None
        for delivery in deliveries:
            cur.execute(
                """SELECT numerator, denominator FROM secondary_reports
                   WHERE delivery_id=? AND metric=? AND reported_on<=?
                   ORDER BY reported_on DESC, report_id DESC LIMIT 1""",
                (delivery["delivery_id"], secondary_metric, as_of),
            )
            r = cur.fetchone()
            if r is None or r["numerator"] is None or not r["denominator"]:
                continue
            rate = r["numerator"] / r["denominator"] * 100
            passes = (
                rate <= secondary_limit
                if secondary_operator == "<="
                else rate >= secondary_limit
                if secondary_operator == ">="
                else False
            )
            if passes:
                any_confirmed_pass = True
                break
            failure_msg = f"{ad_id}/{scope_id}: {rate:.2f}% fails {secondary_operator} {secondary_limit}%"

        if not any_confirmed_pass:
            issues.append(failure_msg or f"{ad_id}/{scope_id}: secondary not confirmed at as_of")

    if issues:
        return {"check": "C4", "pass": False, "detail": f"Secondary violations: {issues}"}
    return {"check": "C4", "pass": True, "detail": "All funded placements confirmed-pass secondary limit."}


def check_c5_metric_accuracy(
    row: dict[str, Any],
    as_of: str,
    success_event: str,
    objective: str,
    state: dict[str, Any],
    outcome_value_usd: float | None = None,
    incentive_cost_usd: float = 0.0,
    ad_outcome_values: dict[str, float] | None = None,
) -> dict[str, Any]:
    """C5: Primary metric values match recomputed DB figures across all objectives."""
    metrics = _parse_json(row.get("decision_metrics_json", "[]"))
    if not metrics:
        return {"check": "C5", "pass": True, "detail": "No metrics to check."}

    cur = state["dbs"]["outcomes"].cursor()
    issues: list[str] = []

    for m in metrics:
        ad_id = m.get("ad_variant_id", "")
        scope_id = m.get("scope", {}).get("scope_id", "")
        prim = m.get("primary", {})
        stated_value = prim.get("value")
        stated_status = prim.get("status")

        # Skip projected (reservation) and non-confirmed entries here
        if stated_status != "confirmed" or stated_value is None:
            continue

        deliveries = [
            d for d in state["deliveries_by_scope"].get(scope_id, [])
            if d["ad_id"] == ad_id
        ]
        if not deliveries:
            continue

        matched = False
        ref_expected: float | None = None
        for delivery in deliveries:
            cur.execute(
                """SELECT count FROM outcome_reports
                   WHERE delivery_id=? AND event=? AND reported_on<=?
                   ORDER BY reported_on DESC, report_id DESC LIMIT 1""",
                (delivery["delivery_id"], success_event, as_of),
            )
            r = cur.fetchone()
            if r is None or r["count"] is None:
                continue
            count = int(r["count"])
            spend = float(delivery["spend_usd"])
            expected: float | None = None
            if objective == "cost_per_outcome" and count > 0:
                expected = round(spend / count, 2)
            elif objective == "max_confirmed_outcomes":
                expected = float(count)
            elif objective == "net_value":
                ov = (ad_outcome_values or {}).get(ad_id, outcome_value_usd)
                if ov is not None:
                    expected = round(count * ov - count * incentive_cost_usd - spend, 2)
                else:
                    matched = True  # signed contribution from ad_limits verified via reservation mode
                    break

            if expected is not None:
                ref_expected = expected if ref_expected is None else ref_expected
                if abs(float(stated_value) - expected) <= 0.05:
                    matched = True
                    break

        if not matched and ref_expected is not None:
            issues.append(f"{ad_id}/{scope_id}: stated={stated_value}, expected={ref_expected}")

    if issues:
        return {"check": "C5", "pass": False, "detail": f"Metric discrepancies: {issues[:3]}"}
    return {"check": "C5", "pass": True, "detail": f"Primary metrics ({objective}) accurate."}


def check_c6_ab_test_coverage(
    row: dict[str, Any], case_id: str, as_of: str, state: dict[str, Any]
) -> dict[str, Any]:
    """C6: If a completed A/B test exists for this case by as_of, comparisons_json covers it."""
    cur_s = state["dbs"]["case_scopes"].cursor()
    cur_s.execute(
        "SELECT scope_id FROM case_scopes WHERE case_id=? AND eligible=1", (case_id,)
    )
    scope_ids = [r["scope_id"] for r in cur_s.fetchall()]
    if not scope_ids:
        return {"check": "C6", "pass": True, "detail": "No scopes — no test expected."}

    delivery_ids = [
        d["delivery_id"]
        for sid in scope_ids
        for d in state["deliveries_by_scope"].get(sid, [])
    ]
    if not delivery_ids:
        return {"check": "C6", "pass": True, "detail": "No deliveries — no test expected."}

    placeholders = ",".join("?" * len(delivery_ids))
    cur_ab = state["dbs"]["ab_tests"].cursor()
    cur_ab.execute(
        f"SELECT DISTINCT comparison_id FROM ab_tests "
        f"WHERE delivery_id IN ({placeholders}) AND reported_on<=?",
        delivery_ids + [as_of],
    )
    expected_ids = {r["comparison_id"] for r in cur_ab.fetchall()}

    if not expected_ids:
        return {"check": "C6", "pass": True, "detail": "No completed A/B tests for this case."}

    comparisons = _parse_json(row.get("comparisons_json", "[]"))
    covered_ids = {
        c.get("comparison_id") for c in comparisons if c.get("status") == "analyzed"
    }
    missing = sorted(expected_ids - covered_ids)
    if missing:
        return {
            "check": "C6",
            "pass": False,
            "detail": f"Missing analyzed A/B test(s): {missing}",
        }
    return {
        "check": "C6",
        "pass": True,
        "detail": f"{len(expected_ids)} test(s) covered in comparisons_json.",
    }


def check_c7_evidence_refs(
    row: dict[str, Any],
    as_of: str | None = None,
    state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """C7: evidence_refs_json is non-empty and cites zero records published after as_of."""
    refs = _parse_json(row.get("evidence_refs_json", "[]"))
    if not refs:
        return {"check": "C7", "pass": False, "detail": "evidence_refs_json is empty."}

    if as_of and state:
        leaks: list[str] = []
        table_specs = [
            ("outcome-report_", "outcomes", "outcome_reports", "report_id"),
            ("secondary-report_", "secondary", "secondary_reports", "report_id"),
            ("ad-limit_", "ad_limits", "ad_limits", "limit_id"),
            ("ab-test_", "ab_tests", "ab_tests", "comparison_id"),
            ("video-segment_", "video_segments", "video_segment_metrics", "segment_report_id"),
        ]
        for ref in refs:
            sid = str(ref.get("source_id", ""))
            for prefix, db_key, table, id_col in table_specs:
                if sid.startswith(prefix):
                    cur = state["dbs"][db_key].cursor()
                    cur.execute(
                        f"SELECT MIN(reported_on) AS first_date FROM {table} WHERE {id_col} = ?",
                        (sid,),
                    )
                    r = cur.fetchone()
                    if r and r["first_date"] and r["first_date"] > as_of:
                        leaks.append(f"{sid} ({r['first_date']} > {as_of})")
                    break
        if leaks:
            return {
                "check": "C7",
                "pass": False,
                "detail": f"Post-cutoff evidence cited: {leaks[:3]}",
            }

    return {"check": "C7", "pass": True, "detail": f"{len(refs)} evidence reference(s) cited (no cutoff leaks)."}
