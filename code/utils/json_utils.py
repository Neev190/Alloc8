"""Compact JSON serialiser and validator for output.csv cells."""
from __future__ import annotations

import json


def to_json(obj) -> str:
    """Serialise obj to a compact single-line JSON string."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def validate_json_array(s: str) -> bool:
    """Return True if s parses as a JSON array."""
    try:
        return isinstance(json.loads(s), list)
    except Exception:
        return False
