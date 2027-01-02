"""What is kept per contest between the snapshot job's runs, under ``<DFS_STATE_DIR>/stat_lines/``.

Player names, their stat lines and two times: nothing about the entries the lines came from.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

KEEP_FILES = datetime.timedelta(days=7)
VERSION = 1


@dataclass(frozen=True)
class StatLine:
    text: str
    read_at: datetime.datetime


@dataclass
class ContestState:
    """``pairs_failed_at`` starts the single-request cooldown; ``lines`` is by player name."""

    pairs_failed_at: datetime.datetime | None = None
    extras_tried_at: datetime.datetime | None = None
    lines: dict[str, StatLine] = field(default_factory=dict)


def _iso(value: datetime.datetime | None) -> str | None:
    return None if value is None else value.isoformat()


def _aware(value: str) -> datetime.datetime:
    read = datetime.datetime.fromisoformat(value)
    if read.tzinfo is None:
        raise ValueError("time without a zone")
    return read


def _time(value: str | None) -> datetime.datetime | None:
    return None if value is None else _aware(value)


def load_state(path: Path) -> ContestState:
    """The saved state; a fresh one when there is none or it cannot be read."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] != VERSION:
            raise ValueError("unknown version")
        return ContestState(
            pairs_failed_at=_time(data["pairs_failed_at"]),
            extras_tried_at=_time(data["extras_tried_at"]),
            lines={str(n): StatLine(str(t), _aware(at)) for n, (t, at) in data["lines"].items()},
        )
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("stat_lines state unreadable, starting fresh: %s", path)
    return ContestState()


def save_state(path: Path, state: ContestState) -> None:
    """Write atomically; raises ``OSError`` when the state cannot be kept."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "version": VERSION,
        "pairs_failed_at": _iso(state.pairs_failed_at),
        "extras_tried_at": _iso(state.extras_tried_at),
        "lines": {name: [line.text, line.read_at.isoformat()] for name, line in state.lines.items()},
    }
    with tempfile.NamedTemporaryFile("w", dir=path.parent, suffix=".tmp", delete=False, encoding="utf-8") as fp:
        json.dump(data, fp)
    try:
        os.replace(fp.name, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(fp.name)
        raise


def purge_old(directory: Path, now: datetime.datetime) -> None:
    """Delete the files of contests no run has touched for a week."""
    with contextlib.suppress(OSError):
        for path in directory.glob("*"):
            if now.timestamp() - path.stat().st_mtime > KEEP_FILES.total_seconds():
                path.unlink(missing_ok=True)
