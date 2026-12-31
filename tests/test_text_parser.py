"""Unit tests for code/utils/text_parser.py."""
from __future__ import annotations

from utils.text_parser import (
    extract_ad_outcome_values,
    extract_incentive_cost,
    extract_min_outcomes,
    extract_outcome_value,
    extract_shared_cap,
    extract_test_pricing,
    is_reservation_mode,
    wants_net_value_per_spend,
    wants_proposed_test,
)


def test_extract_shared_cap_picks_latest_effective_date():
    q = (
        "The shared cap covers ad_135 and ad_136 together. "
        "The shared cap published and effective on 2026-09-29 was $133. "
        "The shared cap published and effective on 2026-10-05 is $110."
    )
    cap_after = extract_shared_cap(q, as_of="2026-10-06")
    assert cap_after == {"ad_ids": ["ad_135", "ad_136"], "cap_usd": 110.0, "effective_on": "2026-10-05"}

    cap_before = extract_shared_cap(q, as_of="2026-10-01")
    assert cap_before == {"ad_ids": ["ad_135", "ad_136"], "cap_usd": 133.0, "effective_on": "2026-09-29"}

    assert extract_shared_cap(q, as_of="2026-09-01") is None


def test_extract_ad_outcome_values_vs_single():
    q = "Terms are $22 per qualifying unit for ad_09 and $25 for ad_11."
    assert extract_outcome_value(q) is None
    assert extract_ad_outcome_values(q) == {"ad_09": 22.0, "ad_11": 25.0}
    assert extract_outcome_value("Value is $18.50 per qualifying order.") == 18.5


def test_extract_incentive_and_min_outcomes():
    assert extract_incentive_cost("Subtract the per-order incentive of $0.55.") == 0.55
    assert extract_min_outcomes("Require at least 12 confirmed outcomes before funding.") == 12
    assert extract_min_outcomes("No minimum.") is None


def test_extract_test_pricing():
    q1 = "A useful comparison requires at least $24 of media per arm plus a one-time $12 setup fee."
    assert extract_test_pricing(q1) == {
        "media_per_arm_usd": 24.0,
        "setup_fee_usd": 12.0,
        "estimated_cost_usd": 60.0,
    }
    q2 = "A useful comparison requires at least $32 of media per arm."
    assert extract_test_pricing(q2) == {
        "media_per_arm_usd": 32.0,
        "setup_fee_usd": 0.0,
        "estimated_cost_usd": 64.0,
    }
    assert extract_test_pricing("No test cost specified.") is None


def test_intent_helpers():
    assert wants_proposed_test("Design a comparison that tests whether a cue helps.")
    assert wants_proposed_test("Propose a test that gives buyers a size cue earlier.")
    assert not wants_proposed_test("Which ad should receive the remaining budget?")
    assert wants_net_value_per_spend("Show net contribution per dollar of observed ad spend.")
    assert is_reservation_mode("The reservations are full-budget alternatives.")
