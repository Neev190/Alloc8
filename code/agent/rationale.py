"""Builds the rationale text field for each allocation plan, with optional LLM usage tracking."""
from __future__ import annotations

import json
import logging
import os
from typing import Any

from agent.scopes import get_scope_label

log = logging.getLogger("alloc8.rationale")

# Approximate GPT-4o-mini pricing per 1M tokens (USD)
_MODEL_PRICING_PER_1M: dict[str, tuple[float, float]] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
}


def init_usage_tracker() -> dict[str, Any]:
    """Create a mutable token usage tracker dict shared across a single run."""
    return {
        "provider": None,
        "model": None,
        "calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "errors": 0,
        "estimated_cost_usd": 0.0,
    }


def _record_usage(
    tracker: dict[str, Any] | None,
    model: str,
    input_tokens: int,
    output_tokens: int,
) -> None:
    if tracker is None:
        return
    tracker["provider"] = "OpenAI"
    tracker["model"] = model
    tracker["calls"] += 1
    tracker["input_tokens"] += input_tokens
    tracker["output_tokens"] += output_tokens
    in_rate, out_rate = _MODEL_PRICING_PER_1M.get(model, (0.15, 0.60))
    tracker["estimated_cost_usd"] += (
        (input_tokens / 1_000_000) * in_rate + (output_tokens / 1_000_000) * out_rate
    )


def build_rationale(
    case_ctx: dict[str, Any],
    state: dict[str, Any],
    usage_tracker: dict[str, Any] | None = None,
) -> str:
    """
    Build a plain-English rationale string.
    If OPENAI_API_KEY is set, calls the OpenAI API and falls back to the
    deterministic template on error (logging a warning).
    """
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if api_key:
        try:
            return _llm_rationale(case_ctx, api_key, usage_tracker)
        except Exception as exc:
            if usage_tracker is not None:
                usage_tracker["errors"] += 1
            log.warning(
                "%s: LLM rationale failed (%s); falling back to template",
                case_ctx["request"].get("case_id", "?"),
                exc,
            )
    return _template_rationale(case_ctx, state)


def _template_rationale(case_ctx: dict[str, Any], state: dict[str, Any]) -> str:
    """Deterministic template-based rationale."""
    req = case_ctx["request"]
    allocations = case_ctx.get("allocations", [])
    unallocated = float(case_ctx.get("unallocated", 0.0))
    candidates = case_ctx.get("candidates", [])
    comparisons = case_ctx.get("comparisons", [])
    shared_cap = case_ctx.get("shared_cap")
    objective = req.get("objective", "")
    budget = float(req.get("budget_usd", 0) or 0)

    parts: list[str] = []

    if not allocations:
        parts.append(
            f"No eligible placements passed all constraints for this ${budget:.0f} request. "
            "The full budget remains unallocated."
        )
        blocked = [c for c in candidates if c.get("blocked") or c.get("scope_blocked")]
        failing_sec = [
            c
            for c in candidates
            if not c.get("blocked")
            and not c.get("scope_blocked")
            and c.get("secondary", {}).get("meets_limit") is False
        ]
        pending_sec = [
            c
            for c in candidates
            if not c.get("blocked")
            and not c.get("scope_blocked")
            and c.get("secondary", {}).get("status") == "pending"
        ]
        non_pos = [
            c
            for c in candidates
            if not c.get("blocked")
            and (c.get("primary", {}).get("value") is not None)
            and float(c["primary"]["value"]) <= 0
            and objective == "net_value"
        ]
        no_data = [
            c
            for c in candidates
            if not c.get("blocked")
            and c.get("primary", {}).get("status") == "unavailable"
        ]
        if blocked:
            parts.append(f"{len(blocked)} placement(s) were blocked by spend limits.")
        if failing_sec:
            parts.append(
                f"{len(failing_sec)} placement(s) failed the secondary metric limit "
                f"({req.get('secondary_metric')} {req.get('secondary_operator')} "
                f"{req.get('secondary_limit_pct')}%)."
            )
        if pending_sec:
            settles = pending_sec[0].get("secondary", {}).get("settles_on", "")
            parts.append(
                f"{len(pending_sec)} placement(s) had pending secondary reports"
                + (f" (settling {settles})" if settles else "")
                + "."
            )
        if non_pos:
            parts.append(f"{len(non_pos)} reservation option(s) had non-positive projected net value.")
        if no_data:
            parts.append(f"{len(no_data)} placement(s) had no confirmed outcome data.")
        return " ".join(parts)

    funded_desc: list[str] = []
    for alloc in allocations:
        ad_id = alloc["ad_variant_id"]
        scope_id = alloc["scope"]["scope_id"]
        amt = float(alloc["allocation_usd"])
        match = next(
            (
                c
                for c in candidates
                if c.get("ad_id") == ad_id and c.get("scope_id") == scope_id
            ),
            None,
        )
        scope_info = get_scope_label(scope_id, state)
        if match:
            prim = match.get("primary", {})
            sec = match.get("secondary", {})
            prim_val = prim.get("value")
            prim_status = prim.get("status", "")
            sec_val = sec.get("value")
            sec_meets = sec.get("meets_limit")

            if prim_status == "confirmed" and prim_val is not None:
                if objective == "cost_per_outcome":
                    metric_desc = f"${prim_val:.2f} per outcome"
                elif objective == "max_confirmed_outcomes":
                    metric_desc = f"{int(prim_val)} confirmed outcomes"
                elif objective == "net_value":
                    metric_desc = f"${prim_val:.2f} net value"
                    spend = float(match.get("spend_usd") or 0)
                    if case_ctx.get("rank_by_efficiency") and spend > 0:
                        metric_desc += f" (${prim_val / spend:.2f} per $1 spend)"
                else:
                    metric_desc = f"{prim_val}"
            elif prim_status == "projected" and prim_val is not None:
                proj_out = prim.get("projected_outcomes")
                metric_desc = (
                    f"projected ${prim_val:.2f} net value "
                    f"({proj_out} projected outcomes)"
                )
            elif prim_status == "pending":
                metric_desc = "primary metric pending"
            else:
                metric_desc = "metric data unavailable"

            if sec_val is not None and sec_meets:
                sec_desc = f"secondary {sec_val:.1f}% passes limit"
            elif sec_val is None and sec.get("status") == "pending":
                sec_desc = "secondary metric pending"
            else:
                sec_desc = ""

            desc = f"{ad_id} in {scope_info} at ${amt:.0f} ({metric_desc}"
            if sec_desc:
                desc += f", {sec_desc}"
            desc += ")"
            funded_desc.append(desc)
        else:
            funded_desc.append(f"{ad_id} in {scope_info} at ${amt:.0f}")

    parts.append("Fund " + "; ".join(funded_desc) + ".")

    if shared_cap and shared_cap.get("cap_usd") is not None:
        ids = ", ".join(shared_cap.get("ad_ids", []))
        parts.append(
            f"Shared cap of ${shared_cap['cap_usd']:.0f} across {ids} "
            f"(effective {shared_cap.get('effective_on', '?')}) enforced."
        )

    blocked = [c for c in candidates if c.get("blocked")]
    failing_sec = [
        c
        for c in candidates
        if not c.get("blocked") and c.get("secondary", {}).get("meets_limit") is False
    ]
    pending_sec = [
        c
        for c in candidates
        if not c.get("blocked")
        and c.get("secondary", {}).get("status") == "pending"
        and not any(
            a["ad_variant_id"] == c.get("ad_id")
            and a["scope"]["scope_id"] == c.get("scope_id")
            for a in allocations
        )
    ]

    if blocked:
        blocked_ids = ", ".join(sorted({c["ad_id"] for c in blocked}))
        parts.append(f"Excluded blocked ad(s): {blocked_ids}.")
    if failing_sec:
        failing_labels = [
            f"{c['ad_id']} in {get_scope_label(c['scope_id'], state)}"
            for c in failing_sec[:3]
        ]
        parts.append(
            f"Excluded {', '.join(failing_labels)} — failed "
            f"{req.get('secondary_metric')} {req.get('secondary_operator')} "
            f"{req.get('secondary_limit_pct')}%."
        )
    if pending_sec:
        pending_ids = [c["ad_id"] for c in pending_sec[:2]]
        settles = pending_sec[0].get("secondary", {}).get("settles_on", "")
        parts.append(
            f"Secondary metric for {', '.join(pending_ids)} is pending"
            + (f" (settles {settles})" if settles else "")
            + " — not allocated today."
        )

    for comp in comparisons:
        if comp.get("status") == "proposed" and "estimated_cost_usd" in comp:
            fit_word = "fits" if comp.get("fits_budget") else "exceeds"
            timing = ""
            if "fits_deadline" in comp:
                t_word = "meets" if comp["fits_deadline"] else "does not meet"
                timing = (
                    f" Window ({comp['required_window_days']}d) {t_word} "
                    f"the {comp['days_available']}d decision deadline."
                )
            parts.append(
                f"Proposed test costs ${comp['estimated_cost_usd']:.2f} "
                f"and {fit_word} the ${comp['available_for_test_usd']:.2f} remaining balance."
                f"{timing}"
            )

    peer_benchmarks = case_ctx.get("peer_benchmarks", [])
    for pb in peer_benchmarks[:2]:
        parts.append(pb["note"])

    if unallocated > 0:
        parts.append(f"${unallocated:.2f} remains unallocated.")

    return " ".join(parts)


def _llm_rationale(
    case_ctx: dict[str, Any],
    api_key: str,
    usage_tracker: dict[str, Any] | None = None,
) -> str:
    """Generate rationale using OpenAI API and record token usage."""
    import openai

    req = case_ctx["request"]
    allocations = case_ctx.get("allocations", [])
    candidates = case_ctx.get("candidates", [])

    alloc_summary = json.dumps(allocations, separators=(",", ":"))
    cand_summary = [
        {
            "ad_id": c.get("ad_id"),
            "scope_id": c.get("scope_id"),
            "primary_value": c.get("primary", {}).get("value"),
            "primary_status": c.get("primary", {}).get("status"),
            "secondary_value": c.get("secondary", {}).get("value"),
            "secondary_meets": c.get("secondary", {}).get("meets_limit"),
            "blocked": c.get("blocked", False),
        }
        for c in candidates[:8]
    ]

    prompt = (
        "Write a concise 2-3 sentence rationale for this marketing budget allocation plan.\n"
        f"Client question: {req.get('question', '')[:250]}\n"
        f"Objective: {req.get('objective')} | Budget: ${req.get('budget_usd')}\n"
        f"Secondary limit: {req.get('secondary_metric')} {req.get('secondary_operator')} "
        f"{req.get('secondary_limit_pct')}%\n"
        f"Allocations: {alloc_summary}\n"
        f"Candidates evaluated: {json.dumps(cand_summary, separators=(',', ':'))}\n"
        "Write 2-3 plain English sentences. No bullet points. No markdown."
    )

    client = openai.OpenAI(api_key=api_key)
    model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    response = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=200,
        temperature=0.2,
    )
    usage = getattr(response, "usage", None)
    if usage is not None:
        _record_usage(
            usage_tracker,
            model,
            int(getattr(usage, "prompt_tokens", 0) or 0),
            int(getattr(usage, "completion_tokens", 0) or 0),
        )
    content = response.choices[0].message.content or ""
    return content.strip()
