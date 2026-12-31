"""Unit tests for code/agent/allocator.py and evaluator checks."""
from __future__ import annotations

from agent.allocator import allocate, rank_candidates
from evaluator.checks import check_c0_valid_json, check_c3_budget_balance


def _cand(
    ad_id: str,
    scope_id: str,
    prim_val: float,
    spend: float = 50.0,
    prim_status: str = "confirmed",
    sec_meets: bool | None = True,
    sec_status: str = "confirmed",
    blocked: bool = False,
    scope_blocked: bool = False,
    scope_cap: float | None = None,
    ad_limit_cap: float | None = None,
) -> dict:
    return {
        "ad_id": ad_id,
        "scope_id": scope_id,
        "spend_usd": spend,
        "primary": {"value": prim_val, "count": 10, "status": prim_status},
        "secondary": {"value": 4.0, "status": sec_status, "meets_limit": sec_meets},
        "blocked": blocked,
        "scope_blocked": scope_blocked,
        "scope_cap": scope_cap,
        "ad_limit_cap": ad_limit_cap,
    }


def test_shared_cap_limits_combined_spend():
    ranked = rank_candidates(
        [
            _cand("ad_135", "scope_1", 5.0),
            _cand("ad_136", "scope_2", 8.0),
        ],
        objective="cost_per_outcome",
    )
    res = allocate(
        ranked,
        budget=150.0,
        shared_cap={"ad_ids": ["ad_135", "ad_136"], "cap_usd": 110.0, "effective_on": "2026-10-05"},
    )
    total = sum(a["allocation_usd"] for a in res["allocations"])
    assert total == 110.0
    assert res["unallocated"] == 40.0


def test_net_value_efficiency_ranking():
    cands = [
        _cand("ad_53", "scope_46", 343.0, spend=73.0, scope_cap=89.0),   # $4.70/$1
        _cand("ad_53", "scope_101", 329.0, spend=61.0, scope_cap=75.0),  # $5.39/$1
    ]
    ranked = rank_candidates(cands, objective="net_value", rank_by_efficiency=True)
    res = allocate(ranked, budget=125.0)
    assert res["allocations"] == [
        {"ad_variant_id": "ad_53", "scope": {"scope_id": "scope_101"}, "allocation_usd": 75.0},
        {"ad_variant_id": "ad_53", "scope": {"scope_id": "scope_46"}, "allocation_usd": 50.0},
    ]
    assert res["unallocated"] == 0.0


def test_reservation_mode_picks_single_positive_option():
    ranked = rank_candidates(
        [
            _cand("ad_a", "scope_1", 46.65, prim_status="projected", ad_limit_cap=135.0),
            _cand("ad_b", "scope_1", 26.0, prim_status="projected", ad_limit_cap=135.0),
        ],
        objective="net_value",
    )
    res = allocate(ranked, budget=135.0, reservation_mode=True)
    assert len(res["allocations"]) == 1
    assert res["allocations"][0]["ad_variant_id"] == "ad_a"
    assert res["unallocated"] == 0.0

    neg = rank_candidates([_cand("ad_n", "scope_1", -10.0, prim_status="projected")], "net_value")
    res_neg = allocate(neg, budget=135.0, reservation_mode=True)
    assert res_neg["allocations"] == []
    assert res_neg["unallocated"] == 135.0


def test_excludes_pending_and_blocked():
    ranked = rank_candidates(
        [
            _cand("ad_bad_sec", "s1", 1.0, sec_meets=False),
            _cand("ad_pend_sec", "s2", 2.0, sec_status="pending", sec_meets=None),
            _cand("ad_blocked", "s3", 3.0, blocked=True),
            _cand("ad_scope_blk", "s4", 4.0, scope_blocked=True),
            _cand("ad_ok", "s5", 9.0),
        ],
        objective="cost_per_outcome",
    )
    assert [c["ad_id"] for c in ranked] == ["ad_ok"]


def test_evaluator_c0_and_c3_catch_errors():
    bad_json_row = {
        "allocations_json": "{not-a-list}",
        "decision_metrics_json": "[]",
        "creative_recommendations_json": "[]",
        "comparisons_json": "[]",
        "evidence_refs_json": "[]",
    }
    assert check_c0_valid_json(bad_json_row)["pass"] is False

    unbalanced = {"allocations_json": '[{"allocation_usd": 80}]', "unallocated_budget_usd": 10}
    assert check_c3_budget_balance(unbalanced, 100.0)["pass"] is False
    balanced = {"allocations_json": '[{"allocation_usd": 80}]', "unallocated_budget_usd": 20}
    assert check_c3_budget_balance(balanced, 100.0)["pass"] is True
