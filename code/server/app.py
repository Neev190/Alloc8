"""Alloc8 Live API Server (FastAPI).

Serves real-time allocation evaluation, persisted planner approvals,
non-destructive What-If budget simulations, peer/A/B comparison endpoints,
CSV export, and the Alloc8 web UI.

Run from repository root:
    python code/server/app.py
"""
from __future__ import annotations

import csv
import io
import json
import os
import sys
import threading
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

CODE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = CODE_DIR.parent
if str(CODE_DIR) not in sys.path:
    sys.path.insert(0, str(CODE_DIR))

from agent.benchmarks import get_peer_benchmarks
from agent.data_loader import _load_requests, build_state, close_state
from agent.rationale import init_usage_tracker
from evaluator.report_writer import EvaluationReportWriter
from main import process_case, write_usage_report
from server.store import RuntimeStore
from utils.csv_writer import OUTPUT_COLUMNS, CsvOutputWriter

IS_VERCEL = bool(os.environ.get("VERCEL"))
DATASET_DIR = Path(os.environ.get("DATASET_DIR", str(REPO_ROOT / "dataset")))
OUTPUT_PATH = Path(os.environ.get("OUTPUT_PATH", str(REPO_ROOT / "output.csv")))
EVAL_MD_PATH = CODE_DIR / "evaluation" / "evaluation.md"
USAGE_PATH = CODE_DIR / "evaluation" / "usage_report.md"
FRONTEND_DIR = CODE_DIR / "frontend"
DEFAULT_RUNTIME_DB = (
    Path("/tmp/alloc8-runtime.sqlite") if IS_VERCEL else CODE_DIR / "server" / "runtime.sqlite"
)


class ApprovalRequest(BaseModel):
    status: Literal["approved", "needs_revision", "pending"] = "approved"
    reviewer: str = Field(default="Priya · Senior Media Planner", min_length=1, max_length=120)
    note: str = Field(default="", max_length=1000)


class SimulateRequest(BaseModel):
    budget_usd: float = Field(..., ge=0, le=1_000_000)
    as_of: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")


class AppContext:
    def __init__(self, runtime_db_path: Path | None = None):
        self.lock = threading.RLock()
        self.store = RuntimeStore(runtime_db_path or Path(os.environ.get("ALLOC8_RUNTIME_DB", str(DEFAULT_RUNTIME_DB))))
        self.state: dict[str, Any] = {}
        self.requests: list[dict[str, str]] = []
        self.requests_by_id: dict[str, dict[str, str]] = {}
        self.cases_cache: dict[str, dict[str, Any]] = {}
        self.case_order: list[str] = []
        self.summary_cache: dict[str, Any] = {}
        self.comparisons_cache: list[dict[str, Any]] = []

    def startup(self) -> None:
        with self.lock:
            if self.state and self.case_order:
                return
            self.state = build_state(repo_root=REPO_ROOT, dataset_dir=DATASET_DIR)
            self.requests = _load_requests(DATASET_DIR / "marketing_requests.csv")
            self.requests_by_id = {r["case_id"]: r for r in self.requests}
            self.run_pipeline(persist_files=False, trigger_source="startup")

    def ensure_started(self) -> None:
        if not self.state or not self.case_order:
            self.startup()

    def shutdown(self) -> None:
        with self.lock:
            if self.state:
                close_state(self.state)
                self.state = {}

    def _serialize_case(
        self,
        req: dict[str, str],
        row: dict[str, Any],
        checks: list[dict[str, Any]],
        peer_benchmarks: list[dict[str, Any]],
    ) -> dict[str, Any]:
        cid = req["case_id"]
        campaign_id = req.get("campaign_id", "")
        brand_slug = self.state["campaign_map"].get(campaign_id, campaign_id)
        brand = next(
            (
                a["brand"]
                for a in self.state["ads"].values()
                if a.get("campaign_id") == campaign_id and a.get("ad_source") == "campaign"
            ),
            brand_slug,
        )
        allocs = json.loads(row["allocations_json"])
        metrics = json.loads(row["decision_metrics_json"])
        comps = json.loads(row["comparisons_json"])
        creative = json.loads(row["creative_recommendations_json"])
        refs = json.loads(row["evidence_refs_json"])
        budget = float(req.get("budget_usd", 0) or 0)
        allocated = round(sum(float(a["allocation_usd"]) for a in allocs), 2)
        unalloc = round(float(row["unallocated_budget_usd"]), 2)
        passed = all(c["pass"] for c in checks)

        return {
            "case_id": cid,
            "campaign_id": campaign_id,
            "brand": brand,
            "question": req.get("question", ""),
            "as_of": req.get("as_of", ""),
            "decision_deadline": req.get("decision_deadline", ""),
            "budget_usd": budget,
            "objective": req.get("objective", ""),
            "success_event": req.get("success_event", ""),
            "secondary_metric": req.get("secondary_metric", ""),
            "secondary_operator": req.get("secondary_operator", ""),
            "secondary_limit_pct": req.get("secondary_limit_pct", ""),
            "allocations": allocs,
            "allocated_usd": allocated,
            "unallocated_usd": unalloc,
            "metrics": metrics,
            "comparisons": comps,
            "peer_benchmarks": peer_benchmarks,
            "creative": creative,
            "evidence_count": len(refs),
            "evidence_ids": [str(r.get("source_id", "")) for r in refs[:8] if r.get("source_id")],
            "evidence_refs": refs,
            "rationale": row.get("rationale", ""),
            "verdict": "PASS" if passed else "FAIL",
            "checks": [
                f"- {c['check']} {'✓' if c['pass'] else '✗'} — {c['detail']}" for c in checks
            ],
            "checks_structured": checks,
            "brief_excerpt": (self.state["briefs"].get(campaign_id, "") or "")[:600],
        }

    def run_pipeline(
        self, persist_files: bool = True, trigger_source: str = "api"
    ) -> dict[str, Any]:
        with self.lock:
            t0 = time.perf_counter()
            usage_tracker = init_usage_tracker()
            new_cases: dict[str, dict[str, Any]] = {}
            new_order: list[str] = []
            new_comparisons: list[dict[str, Any]] = []
            total_budget = 0.0
            total_allocated = 0.0
            pass_count = 0
            fail_count = 0
            zero_alloc = 0
            with_comps = 0
            with_creative = 0

            csv_ctx = CsvOutputWriter(OUTPUT_PATH) if persist_files else None
            eval_ctx = EvaluationReportWriter(EVAL_MD_PATH) if persist_files else None

            try:
                for req in self.requests:
                    row, checks = process_case(req, self.state, usage_tracker=usage_tracker)
                    peers = get_peer_benchmarks(
                        req.get("question", ""),
                        req.get("as_of", ""),
                        req.get("success_event", ""),
                        req.get("secondary_metric", ""),
                        self.state,
                    )
                    if csv_ctx:
                        csv_ctx.write_row(row)
                    if eval_ctx:
                        eval_ctx.write_verdict(req["case_id"], checks)

                    case_obj = self._serialize_case(req, row, checks, peers)
                    cid = case_obj["case_id"]
                    new_cases[cid] = case_obj
                    new_order.append(cid)

                    total_budget += case_obj["budget_usd"]
                    total_allocated += case_obj["allocated_usd"]
                    if case_obj["verdict"] == "PASS":
                        pass_count += 1
                    else:
                        fail_count += 1
                    if not case_obj["allocations"]:
                        zero_alloc += 1
                    if case_obj["comparisons"]:
                        with_comps += 1
                        for comp in case_obj["comparisons"]:
                            new_comparisons.append(
                                {
                                    "case_id": cid,
                                    "brand": case_obj["brand"],
                                    "kind": comp.get("status", "analyzed"),
                                    "comparison": comp,
                                }
                            )
                    for pb in peers:
                        new_comparisons.append(
                            {
                                "case_id": cid,
                                "brand": case_obj["brand"],
                                "kind": "peer",
                                "peer": pb,
                            }
                        )
                    if case_obj["creative"]:
                        with_creative += 1

                if csv_ctx:
                    csv_ctx.close()
                if eval_ctx:
                    eval_ctx.close()
            except Exception:
                if csv_ctx:
                    csv_ctx.abort()
                if eval_ctx:
                    eval_ctx.abort()
                raise

            elapsed_s = time.perf_counter() - t0
            elapsed_ms = elapsed_s * 1000.0
            if persist_files:
                write_usage_report(elapsed_s, len(new_order), USAGE_PATH, usage_tracker=usage_tracker)

            util_pct = round(total_allocated / total_budget * 100, 1) if total_budget else 0.0
            run_meta = self.store.record_run(
                total_cases=len(new_order),
                pass_count=pass_count,
                fail_count=fail_count,
                elapsed_ms=elapsed_ms,
                budget_utilisation_pct=util_pct,
                trigger_source=trigger_source,
            )

            self.cases_cache = new_cases
            self.case_order = new_order
            self.comparisons_cache = new_comparisons
            self.summary_cache = {
                "total_cases": len(new_order),
                "pass_count": pass_count,
                "fail_count": fail_count,
                "zero_alloc_count": zero_alloc,
                "with_comparisons": with_comps,
                "with_creative": with_creative,
                "peer_benchmark_count": sum(1 for c in new_comparisons if c["kind"] == "peer"),
                "total_budget_usd": round(total_budget, 2),
                "total_allocated_usd": round(total_allocated, 2),
                "budget_utilisation_pct": util_pct,
                "last_run": run_meta,
            }
            return self.get_summary()

    def get_summary(self) -> dict[str, Any]:
        with self.lock:
            approvals = self.store.list_approvals()
            approved_count = sum(1 for a in approvals.values() if a["status"] == "approved")
            revision_count = sum(1 for a in approvals.values() if a["status"] == "needs_revision")
            return {
                **self.summary_cache,
                "approved_count": approved_count,
                "needs_revision_count": revision_count,
                "api_mode": "live",
            }


ctx = AppContext()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    ctx.startup()
    try:
        yield
    finally:
        ctx.shutdown()


app = FastAPI(
    title="Alloc8 API",
    version="1.0.0",
    description="Real-time campaign budget allocation, C0–C7 evaluator, approval workflow, and what-if simulator.",
    lifespan=lifespan,
)


@app.middleware("http")
async def _ensure_context_ready(request, call_next):
    if request.url.path.startswith("/api/"):
        ctx.ensure_started()
    return await call_next(request)


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "mode": "live",
        "cases_loaded": len(ctx.case_order),
        "briefs_loaded": sum(1 for v in ctx.state.get("briefs", {}).values() if v),
        "last_run": ctx.store.latest_run(),
    }


@app.get("/api/summary")
def summary() -> dict[str, Any]:
    return ctx.get_summary()


@app.get("/api/cases")
def list_cases(
    q: str = Query(default="", max_length=120),
    verdict: str = Query(default="all"),
    objective: str = Query(default="all"),
    approval: str = Query(default="all"),
    include_full: bool = Query(default=False),
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
) -> dict[str, Any]:
    approvals = ctx.store.list_approvals()
    q_low = q.strip().lower()
    matched: list[dict[str, Any]] = []

    for cid in ctx.case_order:
        c = ctx.cases_cache[cid]
        appr = approvals.get(cid)
        appr_status = appr["status"] if appr else "pending"

        if verdict != "all" and c["verdict"] != verdict.upper():
            continue
        if objective != "all" and c["objective"] != objective:
            continue
        if approval != "all" and appr_status != approval:
            continue
        if q_low and not (
            q_low in c["case_id"].lower()
            or q_low in c["brand"].lower()
            or q_low in c["objective"].lower()
            or q_low in c["question"].lower()
        ):
            continue

        item = dict(c) if include_full else {k: v for k, v in c.items() if k != "evidence_refs"}
        item["approval"] = appr
        item["approval_status"] = appr_status
        matched.append(item)

    page = matched[offset : offset + limit]
    return {"total": len(matched), "offset": offset, "limit": limit, "cases": page}


@app.get("/api/cases/{case_id}")
def get_case(case_id: str) -> dict[str, Any]:
    case_obj = ctx.cases_cache.get(case_id)
    if case_obj is None:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")
    appr = ctx.store.get_approval(case_id)
    return {
        **case_obj,
        "approval": appr,
        "approval_status": appr["status"] if appr else "pending",
    }


@app.post("/api/cases/{case_id}/simulate")
def simulate_case(case_id: str, payload: SimulateRequest) -> dict[str, Any]:
    """Non-destructively recompute one case with a hypothetical budget and/or as_of cutoff."""
    base_req = ctx.requests_by_id.get(case_id)
    if base_req is None:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")

    sim_req = dict(base_req)
    sim_req["budget_usd"] = str(round(payload.budget_usd, 2))
    if payload.as_of:
        sim_req["as_of"] = payload.as_of

    with ctx.lock:
        row, checks = process_case(sim_req, ctx.state)
        peers = get_peer_benchmarks(
            sim_req.get("question", ""),
            sim_req.get("as_of", ""),
            sim_req.get("success_event", ""),
            sim_req.get("secondary_metric", ""),
            ctx.state,
        )
        result = ctx._serialize_case(sim_req, row, checks, peers)
    result["simulated"] = True
    result["baseline_budget_usd"] = float(base_req.get("budget_usd", 0) or 0)
    result["baseline_as_of"] = base_req.get("as_of", "")
    return result


@app.post("/api/cases/{case_id}/approve")
def approve_case(case_id: str, payload: ApprovalRequest) -> dict[str, Any]:
    case_obj = ctx.cases_cache.get(case_id)
    if case_obj is None:
        raise HTTPException(status_code=404, detail=f"Case not found: {case_id}")
    rec = ctx.store.set_approval(
        case_id=case_id,
        status=payload.status,
        reviewer=payload.reviewer,
        note=payload.note,
        allocated_usd=case_obj["allocated_usd"],
        budget_usd=case_obj["budget_usd"],
    )
    return {"approval": rec, "summary": ctx.get_summary()}


@app.get("/api/approvals")
def list_approvals() -> dict[str, Any]:
    approvals = ctx.store.list_approvals()
    return {"count": len(approvals), "approvals": list(approvals.values())}


@app.post("/api/run")
def run_evaluator() -> dict[str, Any]:
    """Re-run the full 500-case allocation and C0–C7 evaluator pipeline live."""
    return ctx.run_pipeline(persist_files=not IS_VERCEL, trigger_source="ui")


@app.get("/api/comparisons")
def list_comparisons(
    kind: str = Query(default="all", pattern="^(all|analyzed|proposed|peer)$"),
    q: str = Query(default="", max_length=120),
) -> dict[str, Any]:
    q_low = q.strip().lower()
    items = [
        item
        for item in ctx.comparisons_cache
        if (kind == "all" or item["kind"] == kind)
        and (
            not q_low
            or q_low in item["case_id"].lower()
            or q_low in item["brand"].lower()
        )
    ]
    return {"total": len(items), "items": items}


@app.get("/api/export/output.csv")
def export_output_csv() -> Response:
    if OUTPUT_PATH.exists():
        return FileResponse(
            path=str(OUTPUT_PATH),
            media_type="text/csv",
            filename="output.csv",
        )
    # Fallback: generate CSV in memory when output.csv does not exist yet (e.g. fresh checkout / serverless)
    buf = io.StringIO()
    buf.write(",".join(OUTPUT_COLUMNS) + "\n")
    writer = csv.writer(buf, quoting=csv.QUOTE_ALL)
    for cid in ctx.case_order:
        c = ctx.cases_cache[cid]
        writer.writerow(
            [
                c["case_id"],
                json.dumps(c["allocations"], separators=(",", ":"), ensure_ascii=False),
                c["unallocated_usd"],
                json.dumps(c["metrics"], separators=(",", ":"), ensure_ascii=False),
                json.dumps(c["creative"], separators=(",", ":"), ensure_ascii=False),
                json.dumps(c["comparisons"], separators=(",", ":"), ensure_ascii=False),
                json.dumps(c["evidence_refs"], separators=(",", ":"), ensure_ascii=False),
                c["rationale"],
            ]
        )
    return Response(
        content=buf.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="output.csv"'},
    )


# Serve the existing frontend directly at /
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "127.0.0.1")
    uvicorn.run("server.app:app", host=host, port=port, reload=False, app_dir=str(CODE_DIR))
