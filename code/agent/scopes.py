"""Eligible scope retrieval and ad-limit/cap resolution."""
from __future__ import annotations

from typing import Any

from utils.text_parser import extract_signed_contribution


def get_eligible_scopes(case_id: str, state: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Return list of eligible scopes for this case.
    Scopes with max_spend_usd=0 are returned but flagged as scope_blocked=True.
    """
    cur = state["dbs"]["case_scopes"].cursor()
    cur.execute(
        """
        SELECT scope_id, country, region, audience, platform, channel,
               device, os, language, age_band, max_spend_usd
        FROM case_scopes
        WHERE case_id = ? AND eligible = 1
        ORDER BY scope_id ASC
        """,
        (case_id,),
    )
    scopes: list[dict[str, Any]] = []
    for row in cur.fetchall():
        d = dict(row)
        d["scope_blocked"] = d["max_spend_usd"] is not None and d["max_spend_usd"] == 0.0
        scopes.append(d)
    return scopes


def get_ad_limit(
    scope_id: str, ad_id: str, as_of: str, state: dict[str, Any]
) -> dict[str, Any]:
    """
    Return the effective ad limit for (ad_id, scope_id) at as_of.
    Returns:
      {'blocked': bool, 'cap_usd': float|None, 'limit_id': str|None,
       'reason': str|None, 'signed_contribution_usd': float|None}
    """
    cur = state["dbs"]["ad_limits"].cursor()
    cur.execute(
        """
        SELECT limit_id, max_spend_usd, reason
        FROM ad_limits
        WHERE scope_id = ? AND ad_id = ?
          AND effective_on <= ? AND reported_on <= ?
        ORDER BY effective_on DESC, reported_on DESC, limit_id DESC
        LIMIT 1
        """,
        (scope_id, ad_id, as_of, as_of),
    )
    row = cur.fetchone()
    if row is None:
        return {
            "blocked": False,
            "cap_usd": None,
            "limit_id": None,
            "reason": None,
            "signed_contribution_usd": None,
        }
    d = dict(row)
    blocked = d["max_spend_usd"] == 0.0
    cap = None if blocked else d["max_spend_usd"]
    reason = d["reason"]
    return {
        "blocked": blocked,
        "cap_usd": cap,
        "limit_id": d["limit_id"],
        "reason": reason,
        "signed_contribution_usd": extract_signed_contribution(reason),
    }


def get_scope_label(scope_id: str, state: dict[str, Any]) -> str:
    """Return human-readable region/country label for a scope_id using cached metadata."""
    meta = state.get("scope_meta", {}).get(scope_id)
    if meta:
        return meta.get("region") or meta.get("country") or scope_id
    cur = state["dbs"]["case_scopes"].cursor()
    cur.execute(
        "SELECT region, country FROM case_scopes WHERE scope_id = ? LIMIT 1",
        (scope_id,),
    )
    row = cur.fetchone()
    if row:
        return row["region"] or row["country"] or scope_id
    return scope_id


def effective_cap(
    budget_remaining: float,
    scope_max_spend: float | None,
    ad_cap: float | None,
) -> float:
    """
    Return the effective spend cap: min of all applicable limits.
    None means no limit from that source.
    scope_max_spend=0 is handled upstream (scope_blocked=True).
    """
    caps = [budget_remaining]
    if scope_max_spend is not None and scope_max_spend > 0:
        caps.append(scope_max_spend)
    if ad_cap is not None:
        caps.append(ad_cap)
    return max(0.0, round(min(caps), 2))
