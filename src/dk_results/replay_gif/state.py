"""What the GIF job keeps between runs, in ``state.json`` in its directory.

``since`` is when posting was switched on: no contest whose results message is older is ever posted. A contest's
``status`` is "waiting" (to be tried), "posting" (a send was started and its end never saved), "posted",
"skipped" (no VIP in the cash, or nothing to draw; never tried again) or "gave_up".
"""

from __future__ import annotations

import dataclasses
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from dk_results.services.json_stable import to_compact_json

logger = logging.getLogger(__name__)

STATE_NAME = "state.json"
STATE_VERSION = 1


@dataclass
class Contest:
    """``attempts`` counts the tries at making and sending the GIF; ``reason`` is what stopped the last one."""

    status: Literal["waiting", "posting", "posted", "skipped", "gave_up"] = "waiting"
    attempts: int = 0
    reason: str = "the replay is not final"


@dataclass
class State:
    since: str
    contests: dict[str, Contest] = field(default_factory=dict)


def load(directory: Path) -> State | None:
    """The saved state; ``None`` when there is none or it cannot be read, so that nothing older is posted."""
    try:
        body = json.loads((directory / STATE_NAME).read_text(encoding="utf-8"))
        if body["version"] != STATE_VERSION:
            raise ValueError("unknown state version")
        contests = {key: Contest(**value) for key, value in body["contests"].items()}
        return State(body["since"], contests)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        logger.warning("replay_gif damaged state, starting again from now", exc_info=True)
        return None


def save(directory: Path, state: State) -> None:
    """Replace the saved state; it is on disk when this returns."""
    temporary = directory / f"{STATE_NAME}.tmp"
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(to_compact_json({"version": STATE_VERSION, **dataclasses.asdict(state)}))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, directory / STATE_NAME)
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def forget(directory: Path) -> None:
    """Drop the state, so that switching posting on again starts from then."""
    (directory / STATE_NAME).unlink(missing_ok=True)
