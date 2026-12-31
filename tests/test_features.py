"""Unit & integration tests for peer benchmarks, creative briefs, deadline checks, and LLM tracking."""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from agent.data_loader import _load_requests, build_state, close_state
from agent.rationale import build_rationale, init_usage_tracker
from main import process_case

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def app_state():
    state = build_state(repo_root=REPO_ROOT)
    yield state
    close_state(state)


def test_peer_benchmark_case_68(app_state):
    reqs = {r["case_id"]: r for r in _load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")}
    row, checks = process_case(reqs["case_68"], app_state)
    refs = json.loads(row["evidence_refs_json"])
    assert any(r["source_id"] == "delivery_1977" for r in refs)
    assert "New Balance" in row["rationale"]
    assert all(c["pass"] for c in checks)


def test_creative_brief_case_275(app_state):
    reqs = {r["case_id"]: r for r in _load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")}
    row, checks = process_case(reqs["case_275"], app_state)
    recs = json.loads(row["creative_recommendations_json"])
    assert any(r.get("ad_variant_id") is None and r.get("element") == "new creative brief" for r in recs)
    assert all(c["pass"] for c in checks)


def test_proposed_test_includes_deadline_feasibility(app_state):
    reqs = {r["case_id"]: r for r in _load_requests(REPO_ROOT / "dataset" / "marketing_requests.csv")}
    row, checks = process_case(reqs["case_182"], app_state)
    comps = json.loads(row["comparisons_json"])
    proposed = [c for c in comps if c.get("status") == "proposed"]
    assert len(proposed) == 1
    p = proposed[0]
    assert p["estimated_cost_usd"] == 60.0
    assert p["days_available"] == 4
    assert p["required_window_days"] == 5
    assert p["fits_deadline"] is False
    assert all(c["pass"] for c in checks)


def test_llm_rationale_token_tracking_and_fallback(monkeypatch, app_state):
    tracker = init_usage_tracker()
    case_ctx = {
        "request": {
            "case_id": "case_test",
            "question": "Which ad?",
            "objective": "cost_per_outcome",
            "budget_usd": "100",
            "secondary_metric": "return_rate",
            "secondary_operator": "<=",
            "secondary_limit_pct": "10",
        },
        "allocations": [],
        "unallocated": 100.0,
        "candidates": [],
        "comparisons": [],
    }

    fake_usage = types.SimpleNamespace(prompt_tokens=120, completion_tokens=45)
    fake_msg = types.SimpleNamespace(content="Mocked LLM rationale.")
    fake_resp = types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=fake_msg)],
        usage=fake_usage,
    )

    class FakeCompletions:
        @staticmethod
        def create(**kwargs):
            return fake_resp

    class FakeOpenAI:
        def __init__(self, api_key: str):
            self.chat = types.SimpleNamespace(completions=FakeCompletions())

    fake_openai = types.SimpleNamespace(OpenAI=FakeOpenAI)
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-dummy")

    text = build_rationale(case_ctx, app_state, usage_tracker=tracker)
    assert text == "Mocked LLM rationale."
    assert tracker["calls"] == 1
    assert tracker["input_tokens"] == 120
    assert tracker["output_tokens"] == 45
    assert tracker["estimated_cost_usd"] > 0

    # Verify fallback on LLM error logs/increments errors cleanly
    class FailingOpenAI:
        def __init__(self, api_key: str):
            raise RuntimeError("boom")

    monkeypatch.setitem(sys.modules, "openai", types.SimpleNamespace(OpenAI=FailingOpenAI))
    fallback = build_rationale(case_ctx, app_state, usage_tracker=tracker)
    assert "No eligible placements" in fallback
    assert tracker["errors"] == 1
