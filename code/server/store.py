"""SQLite persistence for workflow approvals and evaluator run history.

Stored separately from read-only `dataset/` databases.
"""
from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class RuntimeStore:
    """Thread-safe lightweight SQLite store for approvals and pipeline runs."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), check_same_thread=False)
        con.row_factory = sqlite3.Row
        return con

    def _init_schema(self) -> None:
        con = self._connect()
        try:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS approvals (
                    case_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL CHECK (status IN ('approved', 'needs_revision', 'pending')),
                    reviewer TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    allocated_usd REAL NOT NULL,
                    budget_usd REAL NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ran_at TEXT NOT NULL,
                    total_cases INTEGER NOT NULL,
                    pass_count INTEGER NOT NULL,
                    fail_count INTEGER NOT NULL,
                    elapsed_ms REAL NOT NULL,
                    budget_utilisation_pct REAL NOT NULL,
                    trigger_source TEXT NOT NULL DEFAULT 'api'
                );
                """
            )
            con.commit()
        finally:
            con.close()

    def get_approval(self, case_id: str) -> dict[str, Any] | None:
        con = self._connect()
        try:
            row = con.execute(
                "SELECT case_id, status, reviewer, note, allocated_usd, budget_usd, updated_at "
                "FROM approvals WHERE case_id = ?",
                (case_id,),
            ).fetchone()
            return dict(row) if row else None
        finally:
            con.close()

    def list_approvals(self) -> dict[str, dict[str, Any]]:
        con = self._connect()
        try:
            rows = con.execute(
                "SELECT case_id, status, reviewer, note, allocated_usd, budget_usd, updated_at "
                "FROM approvals ORDER BY updated_at DESC"
            ).fetchall()
            return {row["case_id"]: dict(row) for row in rows}
        finally:
            con.close()

    def set_approval(
        self,
        case_id: str,
        status: str,
        reviewer: str,
        note: str,
        allocated_usd: float,
        budget_usd: float,
    ) -> dict[str, Any]:
        now = _utc_now()
        con = self._connect()
        try:
            con.execute(
                """
                INSERT INTO approvals (case_id, status, reviewer, note, allocated_usd, budget_usd, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(case_id) DO UPDATE SET
                    status = excluded.status,
                    reviewer = excluded.reviewer,
                    note = excluded.note,
                    allocated_usd = excluded.allocated_usd,
                    budget_usd = excluded.budget_usd,
                    updated_at = excluded.updated_at
                """,
                (case_id, status, reviewer, note, allocated_usd, budget_usd, now),
            )
            con.commit()
        finally:
            con.close()
        return {
            "case_id": case_id,
            "status": status,
            "reviewer": reviewer,
            "note": note,
            "allocated_usd": allocated_usd,
            "budget_usd": budget_usd,
            "updated_at": now,
        }

    def record_run(
        self,
        total_cases: int,
        pass_count: int,
        fail_count: int,
        elapsed_ms: float,
        budget_utilisation_pct: float,
        trigger_source: str = "api",
    ) -> dict[str, Any]:
        now = _utc_now()
        con = self._connect()
        try:
            cur = con.execute(
                """
                INSERT INTO runs (ran_at, total_cases, pass_count, fail_count, elapsed_ms, budget_utilisation_pct, trigger_source)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    now,
                    total_cases,
                    pass_count,
                    fail_count,
                    round(elapsed_ms, 1),
                    budget_utilisation_pct,
                    trigger_source,
                ),
            )
            con.commit()
            run_id = cur.lastrowid
        finally:
            con.close()
        return {
            "run_id": run_id,
            "ran_at": now,
            "total_cases": total_cases,
            "pass_count": pass_count,
            "fail_count": fail_count,
            "elapsed_ms": round(elapsed_ms, 1),
            "budget_utilisation_pct": budget_utilisation_pct,
            "trigger_source": trigger_source,
        }

    def latest_run(self) -> dict[str, Any] | None:
        con = self._connect()
        try:
            row = con.execute(
                "SELECT run_id, ran_at, total_cases, pass_count, fail_count, "
                "elapsed_ms, budget_utilisation_pct, trigger_source "
                "FROM runs ORDER BY run_id DESC LIMIT 1"
            ).fetchone()
            return dict(row) if row else None
        finally:
            con.close()
