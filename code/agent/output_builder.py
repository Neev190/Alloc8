"""Assembles the final 8-column output dict for one case."""
from __future__ import annotations

from typing import Any

from utils.json_utils import to_json


def _dedupe_evidence(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate evidence references by (source_id, detail) preserving order."""
    seen: set[tuple[str, str]] = set()
    deduped: list[dict[str, Any]] = []
    for ref in evidence:
        sid = str(ref.get("source_id", "")).strip()
        if not sid:
            continue
        detail = str(ref.get("detail", "")).strip()
        key = (sid, detail)
        if key not in seen:
            seen.add(key)
            deduped.append({"source_id": sid, "detail": detail})
    return deduped


def build_row(case_ctx: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """
    Assemble all 8 output columns from case_ctx.
    Returns a dict with keys matching OUTPUT_COLUMNS in csv_writer.py.
    """
    del state  # retained for signature compatibility
    req = case_ctx["request"]
    case_id = req["case_id"]
    allocations = case_ctx.get("allocations", [])
    unallocated = round(
        float(case_ctx.get("unallocated", float(req.get("budget_usd", 0) or 0))),
        2,
    )
    candidates = case_ctx.get("candidates", [])
    comparisons_raw = case_ctx.get("comparisons", [])
    creative_recs = case_ctx.get("creative_recommendations", [])
    evidence = _dedupe_evidence(case_ctx.get("evidence", []))
    rationale = case_ctx.get("rationale", "")

    decision_metrics: list[dict[str, Any]] = []
    secondary_metric = req.get("secondary_metric", "")
    secondary_operator = req.get("secondary_operator", "<=")
    secondary_limit = _safe_float(req.get("secondary_limit_pct"))

    for c in candidates:
        if c.get("blocked"):
            continue
        prim = c.get("primary", {})
        sec = c.get("secondary", {})
        entry = {
            "ad_variant_id": c["ad_id"],
            "scope": {"scope_id": c["scope_id"]},
            "spend_usd": c.get("spend_usd"),
            "qualifying_outcomes": prim.get("count"),
            "primary": {
                "name": req.get("success_event", ""),
                "value": prim.get("value"),
                "unit": prim.get("unit", "USD"),
                "status": prim.get("status", "unavailable"),
            },
            "secondary": {
                "name": secondary_metric,
                "value": sec.get("value"),
                "unit": "percent",
                "status": sec.get("status", "unavailable"),
                "operator": secondary_operator,
                "limit": secondary_limit,
                "meets_limit": sec.get("meets_limit"),
            },
        }
        decision_metrics.append(entry)

    comparisons = [
        {k: v for k, v in comp.items() if not k.startswith("_")}
        for comp in comparisons_raw
    ]

    return {
        "case_id": case_id,
        "allocations_json": to_json(allocations),
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": to_json(decision_metrics),
        "creative_recommendations_json": to_json(creative_recs),
        "comparisons_json": to_json(comparisons),
        "evidence_refs_json": to_json(evidence),
        "rationale": rationale,
    }


def _safe_float(val: Any) -> float | None:
    try:
        return float(val) if val not in (None, "") else None
    except (TypeError, ValueError):
        return None
