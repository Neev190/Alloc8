"""
build_data.py — Generate code/frontend/data.js from output.csv and evaluation.md.

Run from repository root:
    python code/frontend/build_data.py
"""
from __future__ import annotations

import csv
import json
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
DATASET = ROOT / "dataset"
OUTPUT_CSV = ROOT / "output.csv"
EVAL_MD = ROOT / "code" / "evaluation" / "evaluation.md"
OUT_JS = Path(__file__).resolve().parent / "data.js"


def load_output() -> list[dict[str, str]]:
    with open(OUTPUT_CSV, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def load_requests() -> dict[str, dict[str, str]]:
    with open(DATASET / "marketing_requests.csv", newline="", encoding="utf-8") as f:
        return {r["case_id"]: r for r in csv.DictReader(f)}


def load_eval_verdicts() -> dict[str, dict]:
    """Parse evaluation.md for per-case verdicts and check lines."""
    verdicts: dict[str, dict] = {}
    if not EVAL_MD.exists():
        return verdicts
    text = EVAL_MD.read_text(encoding="utf-8")
    for block in text.split("## "):
        lines = block.strip().split("\n")
        if not lines:
            continue
        cid = lines[0].strip()
        if not cid.startswith("case_"):
            continue
        verdict = "PASS"
        checks: list[str] = []
        for line in lines[1:]:
            if "**Verdict:**" in line:
                verdict = "FAIL" if "FAIL" in line else "PASS"
            if line.startswith("- C"):
                checks.append(line.strip())
        verdicts[cid] = {"verdict": verdict, "checks": checks}
    return verdicts


def load_brands() -> dict[str, str]:
    """Load campaign_id -> brand mapping with a single read-only SQLite connection."""
    uri = f"{(DATASET / 'ads.sqlite').resolve().as_uri()}?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    try:
        cur = con.cursor()
        cur.execute(
            "SELECT DISTINCT campaign_id, brand FROM ads WHERE ad_source='campaign'"
        )
        return {cid: brand for cid, brand in cur.fetchall()}
    finally:
        con.close()


def build_data() -> None:
    rows = load_output()
    requests = load_requests()
    verdicts = load_eval_verdicts()
    brands = load_brands()

    cases = []
    total_allocated = 0.0
    total_budget = 0.0
    zero_alloc = 0
    with_comps = 0
    with_creative = 0

    for row in rows:
        cid = row["case_id"]
        req = requests.get(cid, {})
        campaign_id = req.get("campaign_id", "")
        brand = brands.get(campaign_id, campaign_id)

        allocs = json.loads(row["allocations_json"])
        metrics = json.loads(row["decision_metrics_json"])
        comps = json.loads(row["comparisons_json"])
        creative = json.loads(row["creative_recommendations_json"])
        refs = json.loads(row["evidence_refs_json"])

        budget = float(req.get("budget_usd", 0) or 0)
        allocated = sum(float(a["allocation_usd"]) for a in allocs)
        unalloc = float(row["unallocated_budget_usd"])

        total_budget += budget
        total_allocated += allocated
        if not allocs:
            zero_alloc += 1
        if comps:
            with_comps += 1
        if creative:
            with_creative += 1

        verdict_info = verdicts.get(cid, {"verdict": "PASS", "checks": []})

        cases.append(
            {
                "case_id": cid,
                "campaign_id": campaign_id,
                "brand": brand,
                "question": req.get("question", "")[:240],
                "as_of": req.get("as_of", ""),
                "budget_usd": budget,
                "objective": req.get("objective", ""),
                "success_event": req.get("success_event", ""),
                "secondary_metric": req.get("secondary_metric", ""),
                "secondary_operator": req.get("secondary_operator", ""),
                "secondary_limit_pct": req.get("secondary_limit_pct", ""),
                "allocations": allocs,
                "allocated_usd": round(allocated, 2),
                "unallocated_usd": round(unalloc, 2),
                "metrics": metrics,
                "comparisons": comps,
                "creative": creative,
                "evidence_count": len(refs),
                "evidence_ids": [str(r.get("source_id", "")) for r in refs[:8] if r.get("source_id")],
                "rationale": row.get("rationale", ""),
                "verdict": verdict_info["verdict"],
                "checks": verdict_info["checks"],
            }
        )

    summary = {
        "total_cases": len(rows),
        "pass_count": sum(1 for c in cases if c["verdict"] == "PASS"),
        "fail_count": sum(1 for c in cases if c["verdict"] == "FAIL"),
        "zero_alloc_count": zero_alloc,
        "with_comparisons": with_comps,
        "with_creative": with_creative,
        "total_budget_usd": round(total_budget, 2),
        "total_allocated_usd": round(total_allocated, 2),
        "budget_utilisation_pct": (
            round(total_allocated / total_budget * 100, 1) if total_budget else 0.0
        ),
    }

    data = {"summary": summary, "cases": cases}
    js = "// Auto-generated by build_data.py — do not edit manually\n"
    js += "window.ALLOC8_DATA = " + json.dumps(data, separators=(",", ":")) + ";\n"

    tmp_path = OUT_JS.with_suffix(".js.tmp")
    tmp_path.write_text(js, encoding="utf-8")
    os.replace(tmp_path, OUT_JS)
    print(f"Written: {OUT_JS}")
    print(
        f"Cases: {len(cases)} | PASS: {summary['pass_count']} | FAIL: {summary['fail_count']}"
    )
    print(f"Budget utilisation: {summary['budget_utilisation_pct']}%")
    print(f"JS size: {len(js):,} bytes")


if __name__ == "__main__":
    build_data()
