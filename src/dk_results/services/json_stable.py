"""Stable JSON serialization helpers shared across exporter modules."""

from __future__ import annotations

import json
from typing import Any


def to_compact_json(payload: Any) -> str:
    """Stable JSON without indentation, for an object a client downloads on demand."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)


def to_stable_json(payload: Any) -> str:
    return (
        json.dumps(
            payload,
            sort_keys=True,
            indent=2,
            separators=(",", ":"),
            ensure_ascii=True,
        )
        + "\n"
    )
