"""A/B test detection, analysis, and proposed test design."""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from agent.metrics import compute_primary, compute_secondary
from agent.scopes import get_scope_label
from utils.text_parser import extract_test_pricing


def find_tests(
    delivery_ids: list[str], as_of: str, state: dict[str, Any]
) -> list[dict[str, Any]]:
    """
    Find completed A/B tests whose deliveries overlap with this case's deliveries.
    Only includes tests with reported_on <= as_of.
    """
    if not delivery_ids:
        return []

    placeholders = ",".join("?" * len(delivery_ids))
    cur = state["dbs"]["ab_tests"].cursor()
    cur.execute(
        f"""
        SELECT DISTINCT comparison_id
        FROM ab_tests
        WHERE delivery_id IN ({placeholders})
          AND reported_on <= ?
        ORDER BY comparison_id ASC
        """,
        delivery_ids + [as_of],
    )
    comparison_ids = [row["comparison_id"] for row in cur.fetchall()]
    if not comparison_ids:
        return []

    tests: list[dict[str, Any]] = []
    for cid in comparison_ids:
        cur.execute(
            """
            SELECT arm_id, delivery_id, assignment_method,
                   changed_element, held_fixed, reported_on
            FROM ab_tests
            WHERE comparison_id = ?
              AND reported_on <= ?
            ORDER BY arm_id ASC, delivery_id ASC
            """,
            (cid, as_of),
        )
        arms = [dict(row) for row in cur.fetchall()]
        tests.append({"comparison_id": cid, "arms": arms})
    return tests


def build_comparison_entry(
    test: dict[str, Any],
    success_event: str,
    secondary_metric: str,
    secondary_operator: str,
    secondary_limit: float,
    as_of: str,
    state: dict[str, Any],
    objective: str = "cost_per_outcome",
    outcome_value_usd: float | None = None,
    incentive_cost_usd: float = 0.0,
) -> dict[str, Any]:
    """Build a comparisons_json entry for a completed A/B test."""
    comparison_id = test["comparison_id"]
    arms = test["arms"]
    if not arms:
        return {}

    changed = arms[0].get("changed_element", "")
    held = arms[0].get("held_fixed", "")

    varied = _extract_changed(changed)
    held_fixed = _extract_held(held)

    arm_entries: list[dict[str, Any]] = []
    findings: list[str] = []

    for arm in arms:
        delivery_id = arm["delivery_id"]
        delivery = state["deliveries_by_id"].get(delivery_id, {})
        if not delivery:
            continue

        prim = compute_primary(
            delivery,
            success_event,
            as_of,
            objective,
            outcome_value_usd,
            incentive_cost_usd,
            state,
        )
        sec = compute_secondary(
            delivery,
            secondary_metric,
            secondary_operator,
            secondary_limit,
            as_of,
            state,
        )

        arm_entries.append(
            {
                "arm_id": arm["arm_id"],
                "delivery_id": delivery_id,
                "primary": {
                    "value": prim.get("value"),
                    "count": prim.get("count"),
                    "status": prim.get("status"),
                },
                "secondary": {
                    "value": sec.get("value"),
                    "status": sec.get("status"),
                    "meets_limit": sec.get("meets_limit"),
                },
            }
        )

        prim_val = prim.get("value")
        prim_count = prim.get("count")
        sec_val = sec.get("value")
        meets = sec.get("meets_limit")
        meets_str = "passes" if meets else ("fails" if meets is False else "pending")
        spend = delivery.get("spend_usd", 0)

        if prim_val is not None:
            if objective == "max_confirmed_outcomes":
                prim_desc = f"{int(prim_val)} outcomes (${spend} spend)"
            elif objective == "net_value":
                prim_desc = f"${prim_val:.2f} net value ({prim_count} outcomes, ${spend} spend)"
            else:
                prim_desc = f"${prim_val:.2f} per outcome ({prim_count} outcomes, ${spend} spend)"
            sec_desc = f"{sec_val}% {meets_str} limit" if sec_val is not None else f"{sec.get('status')}"
            findings.append(f"{arm['arm_id']}: {prim_desc}; secondary {sec_desc}")
        else:
            findings.append(f"{arm['arm_id']}: primary {prim.get('status')}")

    finding = ". ".join(findings) + "." if findings else "Results not available."

    return {
        "status": "analyzed",
        "comparison_id": comparison_id,
        "arms": list(dict.fromkeys(a["arm_id"] for a in arms)),
        "varied": varied,
        "held_fixed": held_fixed,
        "finding": finding,
        "_arm_details": arm_entries,
    }


def _required_secondary_window_days(
    delivery_ids: list[str], secondary_metric: str, state: dict[str, Any]
) -> int | None:
    """Return the maximum known measurement window_days for the case's secondary metric."""
    if not delivery_ids or not secondary_metric:
        return None
    placeholders = ",".join("?" * len(delivery_ids))
    cur = state["dbs"]["secondary"].cursor()
    cur.execute(
        f"""
        SELECT MAX(window_days) AS max_wd
        FROM secondary_reports
        WHERE delivery_id IN ({placeholders}) AND metric = ?
        """,
        delivery_ids + [secondary_metric],
    )
    row = cur.fetchone()
    if row and row["max_wd"] is not None:
        return int(row["max_wd"])
    return None


def build_proposed_test_entry(
    req: dict[str, str],
    allocations: list[dict[str, Any]],
    unallocated: float,
    state: dict[str, Any],
    delivery_ids: list[str] | None = None,
) -> dict[str, Any]:
    """
    Build a `status: 'proposed'` comparisons_json entry when the request asks
    to design or recommend a future A/B test. Includes cost and deadline
    feasibility fields when pricing / decision_deadline are available.
    """
    question = req.get("question", "")
    sec_metric = req.get("secondary_metric", "secondary metric")
    sec_op = req.get("secondary_operator", "<=")
    sec_limit = req.get("secondary_limit_pct", "")
    objective = req.get("objective", "cost_per_outcome")

    lead_ad = allocations[0]["ad_variant_id"] if allocations else "control variant"
    scope_id = allocations[0]["scope"]["scope_id"] if allocations else ""
    market = get_scope_label(scope_id, state) if scope_id else "target market"

    if objective == "cost_per_outcome":
        metric_clause = f"lowers cost per {req.get('success_event', 'outcome')}"
    elif objective == "max_confirmed_outcomes":
        metric_clause = f"increases confirmed {req.get('success_event', 'outcomes')}"
    else:
        metric_clause = "increases net value"

    entry: dict[str, Any] = {
        "status": "proposed",
        "comparison_id": None,
        "arms": [f"control ({lead_ad})", f"variant ({lead_ad} updated creative cue)"],
        "varied": ["single isolated creative or offer cue requested in brief"],
        "held_fixed": [f"{market} audience", "placement", "offer terms", "measurement window"],
        "decision_rule": (
            f"Switch if the test variant {metric_clause} and {sec_metric} stays "
            f"{sec_op} {sec_limit}% after both arms settle."
        ),
    }

    pricing = extract_test_pricing(question)
    if pricing:
        available = round(max(0.0, unallocated), 2)
        est_cost = pricing["estimated_cost_usd"]
        entry["estimated_cost_usd"] = est_cost
        entry["available_for_test_usd"] = available
        entry["fits_budget"] = available >= est_cost

        as_of_str = req.get("as_of", "")
        deadline_str = req.get("decision_deadline", "")
        if as_of_str and deadline_str:
            try:
                days_available = (
                    date.fromisoformat(deadline_str) - date.fromisoformat(as_of_str)
                ).days
                req_wd = _required_secondary_window_days(
                    delivery_ids or [], sec_metric, state
                )
                if req_wd is not None:
                    entry["days_available"] = days_available
                    entry["required_window_days"] = req_wd
                    # Must have strictly more time than measurement window alone or >= for immediate launch
                    entry["fits_deadline"] = days_available >= req_wd
            except ValueError:
                pass

    return entry


def _extract_changed(text: str) -> list[str]:
    """Extract the key change description from changed_element text."""
    if not text:
        return ["unknown"]
    matches = re.findall(r"[Tt]he\s+(.+?)\s+changed", text)
    if matches:
        return [m.strip() for m in matches[:2]]
    matches = re.findall(r"(Added|Removed|Changed)\s+(.+?)(?:\.|$)", text)
    if matches:
        return [f"{m[0].lower()} {m[1].strip()}" for m in matches[:2]]
    first = text.split(".")[0].strip()
    return [first[:80]] if first else ["change not specified"]


def _extract_held(text: str) -> list[str]:
    """Extract held-fixed elements from held_fixed text."""
    if not text:
        return []
    m = re.search(r"[Bb]oth arms shared\s+(.+?)(?:\.|$)", text)
    if m:
        parts = re.split(r",\s*|\s+and\s+", m.group(1))
        return [p.strip().rstrip(".") for p in parts if p.strip()]
    return []
