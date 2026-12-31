"""Budget allocation and candidate ranking logic."""
from __future__ import annotations

from typing import Any


def rank_candidates(
    candidates: list[dict[str, Any]],
    objective: str,
    rank_by_efficiency: bool = False,
) -> list[dict[str, Any]]:
    """
    Sort candidates by primary metric for the given objective.
    Only includes candidates with confirmed-passing secondary metric.
    Excludes blocked (ad-limit or scope-blocked) placements.

    When `rank_by_efficiency=True` and `objective == 'net_value'`, ranks by
    net_value / spend_usd descending (net contribution per dollar of observed spend).
    """
    eligible: list[dict[str, Any]] = []
    for c in candidates:
        if c.get("blocked") or c.get("scope_blocked"):
            continue
        sec = c.get("secondary", {})
        if sec.get("status") != "confirmed" or sec.get("meets_limit") is not True:
            continue
        prim = c.get("primary", {})
        if prim.get("status") == "unavailable":
            continue
        eligible.append(c)

    def sort_key(c: dict[str, Any]) -> tuple[int, float, str, str]:
        prim = c.get("primary", {})
        status = prim.get("status", "unavailable")
        value = prim.get("value")

        pending_rank = 1 if (status == "pending" or value is None) else 0

        if objective == "cost_per_outcome":
            primary_sort = float(value) if value is not None else float("inf")
        elif objective == "max_confirmed_outcomes":
            primary_sort = -(float(value) if value is not None else 0.0)
        elif objective == "net_value":
            if value is None:
                primary_sort = float("inf")
            elif rank_by_efficiency and float(c.get("spend_usd") or 0) > 0:
                primary_sort = -(float(value) / float(c["spend_usd"]))
            else:
                primary_sort = -float(value)
        else:
            primary_sort = float(value) if value is not None else float("inf")

        # Deterministic tie-breakers: scope_id, ad_id
        return (pending_rank, primary_sort, c.get("scope_id", ""), c.get("ad_id", ""))

    return sorted(eligible, key=sort_key)


def allocate(
    ranked: list[dict[str, Any]],
    budget: float,
    min_outcomes: int | None = None,
    shared_cap: dict[str, Any] | None = None,
    reservation_mode: bool = False,
) -> dict[str, Any]:
    """
    Greedily allocate budget to ranked candidates.

    Constraints enforced:
    - Total spend <= budget_usd
    - Per-scope spend <= scope_cap (when set)
    - Per-ad-in-scope spend <= ad_limit_cap (when set)
    - Combined spend across ads in `shared_cap["ad_ids"]` <= `shared_cap["cap_usd"]`
    - One ad per scope by default; a second ad may fill remaining scope capacity
      only when the prior ad hit its ad-level cap.
    - When `reservation_mode=True`, treats candidates as mutually exclusive
      full-budget alternatives: selects at most one with positive net_value.
    """
    remaining = round(max(0.0, budget), 2)
    allocations: list[dict[str, Any]] = []

    if remaining <= 0 or not ranked:
        return {"allocations": allocations, "unallocated": remaining}

    shared_ad_ids: set[str] = set()
    shared_cap_usd: float | None = None
    shared_spent = 0.0
    if shared_cap and shared_cap.get("cap_usd") is not None:
        shared_ad_ids = set(shared_cap.get("ad_ids", []))
        shared_cap_usd = float(shared_cap["cap_usd"])

    # Per-scope state: {scope_id: {spent, ad_cap_hit, scope_cap}}
    scope_state: dict[str, dict[str, Any]] = {}

    for c in ranked:
        if remaining <= 0:
            break

        scope_id = c["scope_id"]
        ad_id = c["ad_id"]
        prim = c.get("primary", {})
        prim_val = prim.get("value")

        # Reservation mode: skip non-positive net value and stop after first booking
        if reservation_mode:
            if prim_val is None or prim_val <= 0:
                continue

        # Scope rule: at most one ad per scope unless prior hit its ad-level cap
        if scope_id in scope_state:
            st = scope_state[scope_id]
            if not st.get("ad_cap_hit"):
                continue
            scope_cap = c.get("scope_cap")
            if scope_cap is not None and (scope_cap - st["spent"]) <= 0:
                continue

        # Minimum outcomes filter
        if min_outcomes is not None:
            count = prim.get("count")
            if count is not None and count < min_outcomes:
                continue

        ad_cap = c.get("ad_limit_cap")
        scope_cap = c.get("scope_cap")
        scope_spent = scope_state.get(scope_id, {}).get("spent", 0.0)

        caps = [remaining]
        if scope_cap is not None and scope_cap > 0:
            caps.append(round(scope_cap - scope_spent, 2))
        if ad_cap is not None:
            caps.append(round(float(ad_cap), 2))
        if shared_cap_usd is not None and ad_id in shared_ad_ids:
            caps.append(round(shared_cap_usd - shared_spent, 2))

        alloc = round(max(0.0, min(caps)), 2)
        if alloc <= 0:
            continue

        # Check whether an ad-level or shared cap constrained this placement
        ad_cap_hit = (
            (ad_cap is not None and abs(alloc - float(ad_cap)) < 0.01)
            or (
                shared_cap_usd is not None
                and ad_id in shared_ad_ids
                and abs(shared_spent + alloc - shared_cap_usd) < 0.01
            )
        )

        allocations.append(
            {
                "ad_variant_id": ad_id,
                "scope": {"scope_id": scope_id},
                "allocation_usd": alloc,
            }
        )
        remaining = round(remaining - alloc, 2)

        if ad_id in shared_ad_ids:
            shared_spent = round(shared_spent + alloc, 2)

        if scope_id not in scope_state:
            scope_state[scope_id] = {
                "spent": 0.0,
                "ad_cap_hit": False,
                "scope_cap": scope_cap,
            }
        scope_state[scope_id]["spent"] = round(scope_state[scope_id]["spent"] + alloc, 2)
        scope_state[scope_id]["ad_cap_hit"] = ad_cap_hit

        if reservation_mode:
            break

    return {
        "allocations": allocations,
        "unallocated": remaining,
    }
