"""Writes evaluation/evaluation.md atomically with one verdict per case."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any


class EvaluationReportWriter:
    """Writes per-case verdicts to evaluation/evaluation.md atomically."""

    def __init__(self, output_path: str | Path):
        self._final_path = Path(output_path)
        self._final_path.parent.mkdir(parents=True, exist_ok=True)
        self._tmp_path = self._final_path.with_suffix(self._final_path.suffix + ".tmp")
        self._f = open(self._tmp_path, "w", encoding="utf-8", newline="\n")
        self._f.write("# Evaluation Report\n\n")
        self._f.write("One verdict per scored case_id.\n\n---\n\n")
        self._pass = 0
        self._fail = 0
        self._closed = False

    def write_verdict(self, case_id: str, checks: list[dict[str, Any]]) -> None:
        """Write one case verdict block."""
        all_pass = all(c["pass"] for c in checks)
        verdict = "PASS" if all_pass else "FAIL"
        if all_pass:
            self._pass += 1
        else:
            self._fail += 1

        lines = [f"## {case_id}\n", f"**Verdict:** {verdict}\n\n"]
        for c in checks:
            icon = "✓" if c["pass"] else "✗"
            lines.append(f"- {c['check']} {icon} — {c['detail']}\n")
        lines.append("\n")
        self._f.write("".join(lines))

    def close(self) -> None:
        """Flush summary, close, and atomically rename to final path."""
        if self._closed:
            return
        total = self._pass + self._fail
        pct = 100.0 * self._pass / max(total, 1)
        summary = (
            "---\n\n## Summary\n\n"
            f"- Total cases: {total}\n"
            f"- PASS: {self._pass} ({pct:.1f}%)\n"
            f"- FAIL: {self._fail}\n"
        )
        self._f.write(summary)
        self._f.flush()
        self._f.close()
        os.replace(self._tmp_path, self._final_path)
        self._closed = True

    def abort(self) -> None:
        """Close and remove temporary file without replacing existing report."""
        if self._closed:
            return
        try:
            self._f.close()
        finally:
            if self._tmp_path.exists():
                self._tmp_path.unlink()
            self._closed = True

    def __enter__(self) -> EvaluationReportWriter:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            self.abort()
        else:
            self.close()

    @property
    def pass_count(self) -> int:
        return self._pass

    @property
    def fail_count(self) -> int:
        return self._fail
