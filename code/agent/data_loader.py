"""
Loads all SQLite databases, campaign briefs, and static lookups once at startup.
Returns a shared `state` dict reused across all requests.
"""
from __future__ import annotations

import csv
import sqlite3
from pathlib import Path
from typing import Any

# Relative to dataset_dir
_DB_FILES = {
    "case_scopes": "case_scopes.sqlite",
    "ads": "ads.sqlite",
    "ad_limits": "ad_limits.sqlite",
    "delivery": "delivery_report.sqlite",
    "outcomes": "outcome_reports.sqlite",
    "secondary": "secondary_reports.sqlite",
    "ab_tests": "ab_tests.sqlite",
    "video_segments": "video_segment_metrics.sqlite",
}

# Explicit aliases where normalized brand name differs from brief filename stem
_BRAND_BRIEF_ALIASES = {
    "atandt": "att",
    "at-and-t": "att",
}


def _open_db(path: Path) -> sqlite3.Connection:
    """Open a SQLite database in read-only mode so input datasets cannot be mutated."""
    if not path.exists():
        raise FileNotFoundError(f"Required database not found: {path}")
    uri = f"{path.resolve().as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True, check_same_thread=False)
    con.row_factory = sqlite3.Row
    return con


def _load_briefs(briefs_dir: Path) -> dict[str, str]:
    """Read all campaign brief .md files keyed by filename stem."""
    briefs: dict[str, str] = {}
    if not briefs_dir.exists():
        return briefs
    for md in sorted(briefs_dir.glob("*.md")):
        briefs[md.stem] = md.read_text(encoding="utf-8")
    return briefs


def _slugify_brand(brand: str) -> str:
    return (
        brand.strip()
        .lower()
        .replace("&", "and")
        .replace("'", "")
        .replace(" ", "-")
    )


def _load_campaign_map(ads_con: sqlite3.Connection) -> dict[str, str]:
    """Return {campaign_id: brand_slug} e.g. {'campaign_01': 'ikea'}."""
    cur = ads_con.cursor()
    cur.execute(
        "SELECT DISTINCT campaign_id, brand FROM ads "
        "WHERE ad_source = 'campaign' ORDER BY campaign_id"
    )
    mapping: dict[str, str] = {}
    for row in cur.fetchall():
        cid = row["campaign_id"]
        if cid not in mapping:
            mapping[cid] = _slugify_brand(row["brand"])
    return mapping


def _resolve_brief(slug: str, brief_texts: dict[str, str]) -> str:
    """Resolve a brand slug to its campaign brief markdown text."""
    if slug in brief_texts:
        return brief_texts[slug]
    alias = _BRAND_BRIEF_ALIASES.get(slug)
    if alias and alias in brief_texts:
        return brief_texts[alias]
    # Also try matching stripped alphanumeric form (e.g. "barnesandnoble")
    compact = "".join(ch for ch in slug if ch.isalnum())
    for key, val in brief_texts.items():
        if "".join(ch for ch in key if ch.isalnum()) == compact:
            return val
    # Fallback prefix match only when unambiguous
    matches = [val for key, val in brief_texts.items() if key.startswith(slug[:5])]
    if len(matches) == 1:
        return matches[0]
    return ""


def _load_requests(requests_path: str | Path) -> list[dict[str, str]]:
    """Load a marketing requests CSV file as a list of dicts."""
    with open(requests_path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def build_state(
    repo_root: str | Path = ".",
    dataset_dir: str | Path | None = None,
) -> dict[str, Any]:
    """
    Open all databases (read-only) and preload static lookup tables.
    Call once at startup; pass the returned dict to all agent functions.
    """
    root = Path(repo_root)
    ds_dir = Path(dataset_dir) if dataset_dir is not None else root / "dataset"

    dbs = {key: _open_db(ds_dir / filename) for key, filename in _DB_FILES.items()}
    brief_texts = _load_briefs(ds_dir / "campaign_briefs")
    campaign_map = _load_campaign_map(dbs["ads"])
    brand_to_campaign = {v: k for k, v in campaign_map.items()}

    briefs: dict[str, str] = {
        cid: _resolve_brief(slug, brief_texts) for cid, slug in campaign_map.items()
    }

    # Pre-load delivery_report into memory indexed by scope_id and delivery_id
    cur = dbs["delivery"].cursor()
    cur.execute(
        "SELECT delivery_id, scope_id, delivery_date, spend_usd, ad_id "
        "FROM delivery_report ORDER BY delivery_date DESC, delivery_id ASC"
    )
    deliveries_by_scope: dict[str, list[dict[str, Any]]] = {}
    deliveries_by_id: dict[str, dict[str, Any]] = {}
    for row in cur.fetchall():
        d = dict(row)
        deliveries_by_scope.setdefault(d["scope_id"], []).append(d)
        deliveries_by_id[d["delivery_id"]] = d

    # Pre-load ads into memory
    cur = dbs["ads"].cursor()
    cur.execute(
        "SELECT ad_id, campaign_id, ad_copy, cta, media_path, ad_source, brand FROM ads"
    )
    ads: dict[str, dict[str, Any]] = {row["ad_id"]: dict(row) for row in cur.fetchall()}

    # Pre-load scope metadata (avoids per-allocation SQLite lookups in rationale.py)
    cur = dbs["case_scopes"].cursor()
    cur.execute(
        "SELECT scope_id, case_id, country, region, eligible, max_spend_usd "
        "FROM case_scopes"
    )
    scope_meta: dict[str, dict[str, Any]] = {}
    for row in cur.fetchall():
        d = dict(row)
        scope_meta[d["scope_id"]] = d

    return {
        "dbs": dbs,
        "dataset_dir": str(ds_dir),
        "briefs": briefs,
        "campaign_map": campaign_map,
        "brand_to_campaign": brand_to_campaign,
        "deliveries_by_scope": deliveries_by_scope,
        "deliveries_by_id": deliveries_by_id,
        "ads": ads,
        "scope_meta": scope_meta,
    }


def close_state(state: dict[str, Any]) -> None:
    """Close all open SQLite connections."""
    for con in state["dbs"].values():
        con.close()
