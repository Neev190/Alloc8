"""Ad copy, CTA, creative briefs, and video segment citations."""
from __future__ import annotations

from typing import Any


def get_ad_detail(ad_id: str, state: dict[str, Any]) -> dict[str, Any]:
    """Return ad metadata: {ad_id, ad_copy, cta, media_path, ad_source, brand}."""
    return state["ads"].get(ad_id, {})


def get_video_segments(
    delivery_id: str, as_of: str, state: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return video segment metrics for a delivery, filtered by as_of."""
    cur = state["dbs"]["video_segments"].cursor()
    cur.execute(
        """
        SELECT segment_report_id, segment_start_ms, segment_end_ms,
               playbacks_at_start, playbacks_at_end, cta_clicks, reported_on
        FROM video_segment_metrics
        WHERE delivery_id = ? AND reported_on <= ?
        ORDER BY segment_start_ms ASC
        """,
        (delivery_id, as_of),
    )
    return [dict(row) for row in cur.fetchall()]


def _ms_to_timestamp(ms: int) -> str:
    """Convert milliseconds to mm:ss format."""
    total_s = ms // 1000
    m = total_s // 60
    s = total_s % 60
    return f"{m:02d}:{s:02d}"


def build_creative_recommendation(
    ad_id: str,
    question: str,
    best_segment: dict[str, Any] | None,
    state: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Build a creative_recommendations_json entry when the question
    asks about copy, CTA, image detail, or video timestamp.
    """
    ad = get_ad_detail(ad_id, state)
    if not ad:
        return None

    ad_copy = ad.get("ad_copy") or ""
    cta = ad.get("cta") or ""
    q_lower = question.lower()

    if best_segment and any(
        kw in q_lower for kw in ("video", "timestamp", "opening", "scene")
    ):
        start = int(best_segment.get("segment_start_ms", 0))
        end = int(best_segment.get("segment_end_ms", 0))
        ts = f"{_ms_to_timestamp(start)}–{_ms_to_timestamp(end)}"
        return {
            "ad_variant_id": ad_id,
            "element": "video opening",
            "proposed_change": "Test opening with the highest-engagement segment first.",
            "reference": ts,
            "source_id": best_segment.get("segment_report_id"),
        }

    if cta and any(kw in q_lower for kw in ("cta", "call to action", "button")):
        return {
            "ad_variant_id": ad_id,
            "element": "call to action",
            "proposed_change": f'Keep the "{cta}" CTA as it is the approved version.',
            "reference": cta,
            "source_id": ad_id,
        }

    if ad_copy and any(
        kw in q_lower for kw in ("copy", "caption", "headline", "wording")
    ):
        snippet = ad_copy[:80].replace("\n", " ").strip()
        return {
            "ad_variant_id": ad_id,
            "element": "ad copy",
            "proposed_change": f'Opening line: "{snippet}…"',
            "reference": snippet,
            "source_id": ad_id,
        }

    return None


def build_creative_brief(
    allocations: list[dict[str, Any]],
    question: str,
    peer_benchmarks: list[dict[str, Any]],
    state: dict[str, Any],
) -> dict[str, Any] | None:
    """
    Build a structured brief for a brand-new creative (`ad_variant_id: null`)
    when the request asks for a new ad or creative brief.
    """
    q_lower = question.lower()
    if not any(
        kw in q_lower
        for kw in ("brief for one new", "new creative", "new still-image", "creative brief")
    ):
        return None

    lead_ad = get_ad_detail(allocations[0]["ad_variant_id"], state) if allocations else {}
    lead_copy = (lead_ad.get("ad_copy") or "").replace("\n", " ").strip()[:100]
    lead_cta = lead_ad.get("cta") or "Learn More"
    peer_hint = ""
    ref_parts: list[str] = []
    if lead_ad.get("ad_id"):
        ref_parts.append(lead_ad["ad_id"])
    if peer_benchmarks:
        p = peer_benchmarks[0]
        peer_hint = f" Borrow visual clarity cues from peer {p['brand']} ({p['ad_id']})."
        ref_parts.append(p["delivery_id"])

    return {
        "ad_variant_id": None,
        "element": "new creative brief",
        "proposed_change": (
            f"Lead with a clear product-in-context scene and specific eligibility cue, "
            f"pair with concise headline derived from '{lead_copy}' and CTA '{lead_cta}'."
            f"{peer_hint}"
        ),
        "reference": ", ".join(ref_parts) if ref_parts else "campaign brief",
    }
