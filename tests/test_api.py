"""API tests for the live FastAPI backend (code/server/app.py)."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server import app as server_app


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    tmp_dir: Path = tmp_path_factory.mktemp("alloc8_runtime")
    tmp_db = tmp_dir / "runtime.sqlite"
    orig_out = server_app.OUTPUT_PATH
    orig_eval = server_app.EVAL_MD_PATH
    orig_usage = server_app.USAGE_PATH
    server_app.OUTPUT_PATH = tmp_dir / "output.csv"
    server_app.EVAL_MD_PATH = tmp_dir / "evaluation.md"
    server_app.USAGE_PATH = tmp_dir / "usage_report.md"
    server_app.ctx = server_app.AppContext(runtime_db_path=tmp_db)
    try:
        with TestClient(server_app.app) as c:
            yield c
    finally:
        server_app.OUTPUT_PATH = orig_out
        server_app.EVAL_MD_PATH = orig_eval
        server_app.USAGE_PATH = orig_usage


def test_health_and_summary(client: TestClient):
    h = client.get("/api/health")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["cases_loaded"] == 500
    assert h.json()["briefs_loaded"] == 30

    s = client.get("/api/summary")
    assert s.status_code == 200
    body = s.json()
    assert body["total_cases"] == 500
    assert body["pass_count"] == 500
    assert body["api_mode"] == "live"
    assert body["peer_benchmark_count"] >= 17


def test_cases_filter_and_detail(client: TestClient):
    res = client.get("/api/cases", params={"q": "case_82"})
    assert res.status_code == 200
    assert res.json()["total"] == 1
    c = res.json()["cases"][0]
    assert c["allocated_usd"] == 110.0
    assert c["unallocated_usd"] == 15.0

    detail = client.get("/api/cases/case_59")
    assert detail.status_code == 200
    d = detail.json()
    assert d["allocations"][0]["ad_variant_id"] == "ad_101"
    assert len(d["evidence_refs"]) > 0
    assert d["brief_excerpt"]

    assert client.get("/api/cases/does_not_exist").status_code == 404


def test_simulate_case_non_destructive(client: TestClient):
    base = client.get("/api/cases/case_82").json()
    sim = client.post("/api/cases/case_82/simulate", json={"budget_usd": 50})
    assert sim.status_code == 200
    s = sim.json()
    assert s["simulated"] is True
    assert s["budget_usd"] == 50.0
    assert s["allocated_usd"] == 50.0
    assert s["baseline_budget_usd"] == base["budget_usd"]

    # Confirm baseline case was NOT mutated
    after = client.get("/api/cases/case_82").json()
    assert after["budget_usd"] == base["budget_usd"]
    assert after["allocated_usd"] == base["allocated_usd"]


def test_approve_case_persists(client: TestClient):
    res = client.post(
        "/api/cases/case_36/approve",
        json={"status": "approved", "reviewer": "Priya", "note": "Looks good"},
    )
    assert res.status_code == 200
    assert res.json()["approval"]["status"] == "approved"
    assert res.json()["summary"]["approved_count"] == 1

    detail = client.get("/api/cases/case_36").json()
    assert detail["approval_status"] == "approved"

    approvals = client.get("/api/approvals").json()
    assert approvals["count"] == 1

    # Reopen to pending
    res2 = client.post("/api/cases/case_36/approve", json={"status": "pending"})
    assert res2.status_code == 200
    assert res2.json()["summary"]["approved_count"] == 0


def test_comparisons_including_peers_and_export(client: TestClient):
    peers = client.get("/api/comparisons", params={"kind": "peer"})
    assert peers.status_code == 200
    assert peers.json()["total"] >= 17

    analyzed = client.get("/api/comparisons", params={"kind": "analyzed"})
    assert analyzed.status_code == 200
    assert analyzed.json()["total"] == 96

    proposed = client.get("/api/comparisons", params={"kind": "proposed"})
    assert proposed.status_code == 200
    assert proposed.json()["total"] == 36

    exp = client.get("/api/export/output.csv")
    assert exp.status_code == 200
    assert "case_id,allocations_json" in exp.text


def test_run_evaluator_endpoint(client: TestClient):
    res = client.post("/api/run")
    assert res.status_code == 200
    body = res.json()
    assert body["total_cases"] == 500
    assert body["pass_count"] == 500
    assert body["last_run"]["trigger_source"] == "ui"
