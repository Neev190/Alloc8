"""End-to-end integration tests against the real sample and scored datasets."""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from agent.data_loader import _load_requests, build_state, close_state
from main import process_case

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def app_state():
    state = build_state(repo_root=REPO_ROOT)
    yield state
    close_state(state)


def test_all_30_campaign_briefs_loaded(app_state):
    missing = [cid for cid, text in app_state["briefs"].items() if not text]
    assert len(app_state["briefs"]) == 30
    assert missing == [], f"Missing campaign briefs: {missing}"


def test_sample_ground_truth_exact_match_37_of_37(app_state):
    sample_reqs = _load_requests(REPO_ROOT / "dataset" / "sample_marketing_requests.csv")
    with open(REPO_ROOT / "dataset" / "sample_output.csv", encoding="utf-8") as f:
        gt = {r["case_id"]: r for r in csv.DictReader(f)}

    assert len(sample_reqs) == 37
    mismatches = []
    for req in sample_reqs:
        row, checks = process_case(req, app_state)
        failed = [c for c in checks if not c["pass"]]
        assert not failed, f"{req['case_id']} failed evaluator: {failed}"

        pred_alloc = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
            for a in json.loads(row["allocations_json"])
        )
        gt_alloc = sorted(
            (a["ad_variant_id"], a["scope"]["scope_id"], round(float(a["allocation_usd"]), 2))
            for a in json.loads(gt[req["case_id"]]["allocations_json"])
        )
        if pred_alloc != gt_alloc:
            mismatches.append((req["case_id"], pred_alloc, gt_alloc))

        assert abs(
            float(row["unallocated_budget_usd"]) - float(gt[req["case_id"]]["unallocated_budget_usd"])
        ) <= 0.01

    assert mismatches == [], f"Allocation mismatches vs ground truth: {mismatches}"


def test_shared_cap_case_82_enforced(app_state):
    reqs = {r["case_id"]: r for r in _load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")}
    row, checks = process_case(reqs["case_82"], app_state)
    allocs = json.loads(row["allocations_json"])
    combined = sum(
        float(a["allocation_usd"]) for a in allocs if a["ad_variant_id"] in {"ad_135", "ad_136"}
    )
    assert combined <= 110.0 + 0.01
    assert all(c["pass"] for c in checks)


def test_reservation_case_59_selects_higher_projected_net_value(app_state):
    reqs = {r["case_id"]: r for r in _load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")}
    row, checks = process_case(reqs["case_59"], app_state)
    allocs = json.loads(row["allocations_json"])
    assert len(allocs) == 1
    assert allocs[0]["ad_variant_id"] == "ad_101"
    assert allocs[0]["allocation_usd"] == 135.0
    assert all(c["pass"] for c in checks)


def test_full_500_cases_pass_all_c0_to_c7_checks(app_state):
    reqs = _load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")
    assert len(reqs) == 500
    failures = []
    for req in reqs:
        row, checks = process_case(req, app_state)
        failed = [c for c in checks if not c["pass"]]
        if failed:
            failures.append((req["case_id"], failed))
    assert failures == [], f"Failed cases ({len(failures)}): {failures[:5]}"
