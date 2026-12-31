"""Peer/competitor delivery benchmarking with strict as_of cutoff enforcement."""
from __future__ import annotations

import re
from typing import Any

_DELIVERY_REF_RE = re.compile(r"\bdelivery_\d+\b")


def get_peer_benchmarks(
    question: str,
    as_of: str,
    success_event: str,
    secondary_metric: str,
    state: dict[str, Any],
) -> list[dict[str, Any]]:
    """
    Extract any peer deliveries explicitly referenced in `question` and load
    their as_of-filtered delivery, outcome, and secondary availability.
    Peer ads are never funded; they are surfaced as benchmark context only.
    """
    delivery_ids = list(dict.fromkeys(_DELIVERY_REF_RE.findall(question)))
    if not delivery_ids:
        return []

    cur_out = state["dbs"]["outcomes"].cursor()
    cur_sec = state["dbs"]["secondary"].cursor()
    benchmarks: list[dict[str, Any]] = []

    for did in delivery_ids:
        delivery = state["deliveries_by_id"].get(did)
        if not delivery:
            continue
        ad_id = delivery.get("ad_id", "")
        ad = state["ads"].get(ad_id, {})
        if ad.get("ad_source") != "peer":
            continue

        cur_out.execute(
            """
            SELECT report_id, count, reported_on
            FROM outcome_reports
            WHERE delivery_id = ? AND event = ? AND reported_on <= ?
            ORDER BY reported_on DESC, report_id DESC
            LIMIT 1
            """,
            (did, success_event, as_of),
        )
        out_row = cur_out.fetchone()

        cur_sec.execute(
            """
            SELECT report_id, numerator, denominator, reported_on
            FROM secondary_reports
            WHERE delivery_id = ? AND metric = ? AND reported_on <= ?
            ORDER BY reported_on DESC, report_id DESC
            LIMIT 1
            """,
            (did, secondary_metric, as_of),
        )
        sec_row = cur_sec.fetchone()

        comparable = bool(
            out_row
            and out_row["count"] is not None
            and sec_row
            and sec_row["numerator"] is not None
            and sec_row["denominator"]
        )

        brand = ad.get("brand") or ad_id
        copy_snippet = (ad.get("ad_copy") or "").replace("\n", " ").strip()[:100]
        cta = ad.get("cta") or ""
        if comparable:
            note = (
                f"Peer benchmark {brand} ({did}/{ad_id}) has comparable outcome and "
                f"secondary data by {as_of}; directional context only, never funded."
            )
        else:
            note = (
                f"Peer reference {brand} ({did}/{ad_id}) lacks comparable client "
                f"outcome/secondary measurements by {as_of}; use for creative inspiration only."
            )

        benchmarks.append(
            {
                "delivery_id": did,
                "ad_id": ad_id,
                "brand": brand,
                "ad_copy": copy_snippet,
                "cta": cta,
                "media_path": ad.get("media_path") or "",
                "spend_usd": delivery.get("spend_usd"),
                "comparable": comparable,
                "outcome_report_id": out_row["report_id"] if out_row else None,
                "secondary_report_id": sec_row["report_id"] if sec_row else None,
                "note": note,
            }
        )

    return benchmarks
