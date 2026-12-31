"""Regex helpers for extracting structured values from free-text fields."""
from __future__ import annotations

import re
from typing import Any

# Matches patterns like "$22 per qualifying unit", "$25 per order", "$42 per unit"
_PER_UNIT_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s+per\s+qualify", re.IGNORECASE)
# "signed contribution terms ... $22 per qualifying unit for ad_09 and $25 for ad_11"
_SIGNED_TERM_RE = re.compile(
    r"\$(\d+(?:\.\d+)?)\s+(?:per\s+qualifying\s+unit\s+)?for\s+(ad_\w+)",
    re.IGNORECASE,
)
# General "$X per" for simple cases
_GENERIC_PER_RE = re.compile(r"\$(\d+(?:\.\d+)?)\s+per\b", re.IGNORECASE)
# Incentive cost: "subtract the per-order incentive ... $0.55"
_INCENTIVE_RE = re.compile(r"per[- ]order\s+incentive.*?\$(\d+(?:\.\d+)?)", re.IGNORECASE)
# Contribution stated inside ad_limits.reason:
# "Contribution is $9.20 per qualifying order, after merchandise..."
_AD_LIMIT_CONTRIB_RE = re.compile(
    r"contribution\s+(?:is\s+)?\$(\d+(?:\.\d+)?)\s+per\s+qualify",
    re.IGNORECASE,
)
# Shared cap clauses — match ALL clauses so we pick the latest effective_on <= as_of
_SHARED_CAP_CLAUSE_RE = re.compile(
    r"shared cap published and effective on (\d{4}-\d{2}-\d{2})\s+(?:was|is)\s+\$(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SHARED_CAP_ADS_RE = re.compile(
    r"shared cap covers\s+((?:ad_\w+(?:\s*,\s*|\s+and\s+))*ad_\w+)\s+together",
    re.IGNORECASE,
)
_AD_ID_RE = re.compile(r"ad_\w+")
_MIN_OUTCOMES_RE = re.compile(
    r"[Rr]equire\s+at\s+least\s+(\d+)\s+confirmed\s+outcomes"
)
# Test pricing clauses:
# "A useful comparison requires at least $24 of media per arm plus a one-time $12 setup fee."
_TEST_MEDIA_PER_ARM_RE = re.compile(
    r"at\s+least\s+\$(\d+(?:\.\d+)?)\s+of\s+media\s+per\s+arm",
    re.IGNORECASE,
)
_TEST_SETUP_FEE_RE = re.compile(
    r"one[- ]time\s+\$(\d+(?:\.\d+)?)\s+(?:setup\s+)?fee",
    re.IGNORECASE,
)
_PROPOSE_TEST_RE = re.compile(
    r"\b(?:propose\s+a\s+test|design\s+a\s+(?:comparison|test)|"
    r"recommend\s+(?:a|an)\s+(?:a/b\s+)?test|what\s+a/b\s+test|"
    r"how\s+would\s+you\s+test|follow[- ]up\s+test|test\s+next)\b",
    re.IGNORECASE,
)
_EFFICIENCY_RANK_RE = re.compile(
    r"\bnet\s+contribution\s+per\s+dollar\b|\bper\s+dollar\s+of\s+(?:observed\s+)?(?:ad\s+)?spend\b",
    re.IGNORECASE,
)
_RESERVATION_MODE_RE = re.compile(
    r"\breservations?\s+are\s+full[- ]budget\s+alternatives\b",
    re.IGNORECASE,
)


def extract_outcome_value(question: str) -> float | None:
    """
    Extract a single per-unit outcome value from question text.
    Returns None if the value is ad-specific (use extract_ad_outcome_values instead)
    or not found.
    """
    if _SIGNED_TERM_RE.search(question):
        return None
    m = _PER_UNIT_RE.search(question)
    if m:
        return float(m.group(1))
    m = _GENERIC_PER_RE.search(question)
    if m:
        return float(m.group(1))
    return None


def extract_ad_outcome_values(question: str) -> dict[str, float]:
    """
    Extract ad-specific per-unit values from text like:
    '$22 per qualifying unit for ad_09 and $25 for ad_11'
    Returns {ad_id: value} or empty dict.
    """
    return {ad_id: float(val) for val, ad_id in _SIGNED_TERM_RE.findall(question)}


def extract_incentive_cost(question: str) -> float:
    """Extract per-order incentive cost from question text. Returns 0.0 if not found."""
    m = _INCENTIVE_RE.search(question)
    return float(m.group(1)) if m else 0.0


def extract_signed_contribution(reason: str | None) -> float | None:
    """
    Extract signed per-qualifying-order contribution from ad_limits.reason.
    Example: 'Contribution is $9.20 per qualifying order, after merchandise...'
    """
    if not reason:
        return None
    m = _AD_LIMIT_CONTRIB_RE.search(reason)
    return float(m.group(1)) if m else None


def extract_shared_cap(
    question: str, as_of: str | None = None
) -> dict[str, Any] | None:
    """
    Detect shared spend caps stated in question text and select the latest one
    with effective_on <= as_of (when as_of is provided).

    Example:
      'The shared cap covers ad_135 and ad_136 together.
       The shared cap published and effective on 2026-09-29 was $133.
       The shared cap published and effective on 2026-10-05 is $110.'
    Returns {'ad_ids': [...], 'cap_usd': float, 'effective_on': str} or None.
    """
    ads_m = _SHARED_CAP_ADS_RE.search(question)
    if not ads_m:
        return None
    ad_ids = _AD_ID_RE.findall(ads_m.group(1))
    if not ad_ids:
        return None

    clauses = [
        (eff_date, float(amount))
        for eff_date, amount in _SHARED_CAP_CLAUSE_RE.findall(question)
    ]
    if not clauses:
        return None

    if as_of is not None:
        clauses = [(d, amt) for d, amt in clauses if d <= as_of]
        if not clauses:
            return None

    # Select the most recent effective date
    eff_date, cap_usd = max(clauses, key=lambda x: x[0])
    return {
        "ad_ids": ad_ids,
        "cap_usd": cap_usd,
        "effective_on": eff_date,
    }


def extract_min_outcomes(question: str) -> int | None:
    """Extract 'Require at least N confirmed outcomes before funding' constraint."""
    m = _MIN_OUTCOMES_RE.search(question)
    return int(m.group(1)) if m else None


def extract_test_pricing(question: str) -> dict[str, float] | None:
    """
    Extract A/B test pricing from question text.
    Returns {'media_per_arm_usd': float, 'setup_fee_usd': float, 'estimated_cost_usd': float}
    or None if no test pricing is mentioned.
    """
    media_m = _TEST_MEDIA_PER_ARM_RE.search(question)
    if not media_m:
        return None
    per_arm = float(media_m.group(1))
    fee_m = _TEST_SETUP_FEE_RE.search(question)
    setup_fee = float(fee_m.group(1)) if fee_m else 0.0
    total = round(2 * per_arm + setup_fee, 2)
    return {
        "media_per_arm_usd": per_arm,
        "setup_fee_usd": setup_fee,
        "estimated_cost_usd": total,
    }


def wants_proposed_test(question: str) -> bool:
    """Return True if the request asks to propose/design a future A/B test."""
    return bool(_PROPOSE_TEST_RE.search(question))


def wants_net_value_per_spend(question: str) -> bool:
    """Return True if the request asks to rank net contribution per dollar of spend."""
    return bool(_EFFICIENCY_RANK_RE.search(question))


def is_reservation_mode(question: str) -> bool:
    """Return True if the request describes full-budget alternative reservations."""
    return bool(_RESERVATION_MODE_RE.search(question))
