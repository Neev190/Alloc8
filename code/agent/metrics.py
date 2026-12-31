"""Primary and secondary metric computation with strict as_of cutoff enforcement."""
from __future__ import annotations

import math
from typing import Any


def _latest_outcome_report(
    delivery_id: str, event: str, as_of: str, state: dict[str, Any]
) -> dict[str, Any] | None:
    """Return the most recent outcome report for (delivery_id, event) by as_of."""
    cur = state["dbs"]["outcomes"].cursor()
    cur.execute(
        """
        SELECT report_id, count, reported_on, settles_on, measurement_definition
        FROM outcome_reports
        WHERE delivery_id = ? AND event = ? AND reported_on <= ?
        ORDER BY reported_on DESC, report_id DESC
        LIMIT 1
        """,
        (delivery_id, event, as_of),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _latest_secondary_report(
    delivery_id: str, metric: str, as_of: str, state: dict[str, Any]
) -> dict[str, Any] | None:
    """Return the most recent secondary report for (delivery_id, metric) by as_of."""
    cur = state["dbs"]["secondary"].cursor()
    cur.execute(
        """
        SELECT report_id, numerator, denominator, window_days, reported_on, settles_on
        FROM secondary_reports
        WHERE delivery_id = ? AND metric = ? AND reported_on <= ?
        ORDER BY reported_on DESC, report_id DESC
        LIMIT 1
        """,
        (delivery_id, metric, as_of),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def compute_primary(
    delivery: dict[str, Any],
    success_event: str,
    as_of: str,
    objective: str,
    outcome_value_usd: float | None,
    incentive_cost_usd: float,
    state: dict[str, Any],
    ad_outcome_value: float | None = None,
    reservation_price_usd: float | None = None,
) -> dict[str, Any]:
    """
    Compute primary metric for one delivery.
    When `reservation_price_usd` is provided for a `net_value` request, projects
    whole qualifying outcomes via floor(reservation_price * count / spend_usd)
    and computes projected net value:
        projected_outcomes * (unit_value - incentive_cost) - reservation_price.
    """
    report = _latest_outcome_report(delivery["delivery_id"], success_event, as_of, state)

    if report is None:
        return {
            "report_id": None,
            "count": None,
            "value": None,
            "unit": _primary_unit(objective),
            "status": "unavailable",
        }

    count = report["count"]
    settles_on = report["settles_on"]

    if count is None:
        status = "pending" if settles_on and settles_on > as_of else "unavailable"
        return {
            "report_id": report["report_id"],
            "count": None,
            "value": None,
            "unit": _primary_unit(objective),
            "status": status,
            "settles_on": settles_on,
        }

    unit_value = outcome_value_usd if ad_outcome_value is None else ad_outcome_value
    spend = float(delivery["spend_usd"])

    if objective == "net_value" and reservation_price_usd is not None:
        if unit_value is None or spend <= 0:
            return {
                "report_id": report["report_id"],
                "count": count,
                "value": None,
                "unit": _primary_unit(objective),
                "status": "unavailable",
            }
        projected_outcomes = math.floor(reservation_price_usd * count / spend)
        net_val = round(
            projected_outcomes * (unit_value - incentive_cost_usd) - reservation_price_usd,
            2,
        )
        return {
            "report_id": report["report_id"],
            "count": count,
            "projected_outcomes": projected_outcomes,
            "reservation_price_usd": round(reservation_price_usd, 2),
            "unit_value_usd": unit_value,
            "value": net_val,
            "unit": _primary_unit(objective),
            "status": "projected",
        }

    value = _compute_value(
        objective,
        count,
        spend,
        unit_value,
        incentive_cost_usd,
    )
    status = "confirmed" if value is not None else "unavailable"
    return {
        "report_id": report["report_id"],
        "count": count,
        "value": value,
        "unit": _primary_unit(objective),
        "status": status,
    }


def _compute_value(
    objective: str,
    count: int,
    spend_usd: float,
    outcome_value_usd: float | None,
    incentive_cost_usd: float,
) -> float | None:
    if objective == "cost_per_outcome":
        if count == 0:
            return None
        return round(spend_usd / count, 2)
    if objective == "max_confirmed_outcomes":
        return count
    if objective == "net_value":
        if outcome_value_usd is None:
            return None
        gross = count * outcome_value_usd
        incentive = count * incentive_cost_usd
        return round(gross - incentive - spend_usd, 2)
    return None


def _primary_unit(objective: str) -> str:
    if objective in ("cost_per_outcome", "net_value"):
        return "USD"
    if objective == "max_confirmed_outcomes":
        return "count"
    return "USD"


def compute_secondary(
    delivery: dict[str, Any],
    metric: str,
    operator: str,
    limit_pct: float,
    as_of: str,
    state: dict[str, Any],
) -> dict[str, Any]:
    """
    Compute secondary metric for one delivery.
    Returns:
      {report_id, numerator, denominator, value, unit, status,
       operator, limit, meets_limit}
    meets_limit: True | False | None (pending/unavailable)
    """
    report = _latest_secondary_report(delivery["delivery_id"], metric, as_of, state)

    base = {
        "operator": operator,
        "limit": limit_pct,
        "unit": "percent",
    }

    if report is None:
        return {
            **base,
            "report_id": None,
            "numerator": None,
            "denominator": None,
            "value": None,
            "status": "unavailable",
            "meets_limit": None,
        }

    numerator = report["numerator"]
    denominator = report["denominator"]
    settles_on = report["settles_on"]

    if numerator is None:
        status = "pending" if settles_on and settles_on > as_of else "unavailable"
        return {
            **base,
            "report_id": report["report_id"],
            "numerator": None,
            "denominator": denominator,
            "value": None,
            "status": status,
            "meets_limit": None,
            "settles_on": settles_on,
        }

    if denominator is None or denominator == 0:
        return {
            **base,
            "report_id": report["report_id"],
            "numerator": numerator,
            "denominator": denominator,
            "value": None,
            "status": "unavailable",
            "meets_limit": None,
        }

    rate = numerator / denominator * 100
    if operator == "<=":
        meets: bool | None = rate <= limit_pct
    elif operator == ">=":
        meets = rate >= limit_pct
    else:
        meets = None

    return {
        **base,
        "report_id": report["report_id"],
        "numerator": numerator,
        "denominator": denominator,
        "value": round(rate, 2),
        "status": "confirmed",
        "meets_limit": meets,
    }
