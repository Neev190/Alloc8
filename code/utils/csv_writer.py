"""Writes output.csv atomically with correct quoting and encoding."""
from __future__ import annotations

import csv
import os
from pathlib import Path
from typing import Any

OUTPUT_COLUMNS = [
    "case_id",
    "allocations_json",
    "unallocated_budget_usd",
    "decision_metrics_json",
    "creative_recommendations_json",
    "comparisons_json",
    "evidence_refs_json",
    "rationale",
]


class CsvOutputWriter:
    """Writes rows to output.csv one at a time, safely via an atomic .tmp rename."""

    def __init__(self, output_path: str | Path):
        self._final_path = Path(output_path)
        self._final_path.parent.mkdir(parents=True, exist_ok=True)
        self._tmp_path = self._final_path.with_suffix(self._final_path.suffix + ".tmp")
        self._f = open(self._tmp_path, "w", newline="", encoding="utf-8")
        self._f.write(",".join(OUTPUT_COLUMNS) + "\n")
        self._writer = csv.writer(self._f, quoting=csv.QUOTE_ALL)
        self._count = 0
        self._closed = False

    def write_row(self, row: dict[str, Any]) -> None:
        """Write one output row. row must have all OUTPUT_COLUMNS keys."""
        self._writer.writerow([row.get(col, "") for col in OUTPUT_COLUMNS])
        self._count += 1

    def close(self) -> None:
        """Flush, close, and atomically rename to final path."""
        if self._closed:
            return
        self._f.flush()
        self._f.close()
        os.replace(self._tmp_path, self._final_path)
        self._closed = True

    def abort(self) -> None:
        """Close and remove temporary file without replacing final output."""
        if self._closed:
            return
        try:
            self._f.close()
        finally:
            if self._tmp_path.exists():
                self._tmp_path.unlink()
            self._closed = True

    def __enter__(self) -> CsvOutputWriter:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.abort()
        else:
            self.close()

    @property
    def rows_written(self) -> int:
        return self._count
