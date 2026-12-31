"""What the live replay job keeps between runs, under ``<DFS_STATE_DIR>/live_replay/``.

``<contest_id>.jsonl`` holds one line per stored snapshot that showed the contest: that snapshot cut down to what
:class:`Timeline` reads. Lines are only appended, oldest first, so a file is always the contest's history up to
its last line. ``index.json`` holds the newest snapshot the job has handled and each contest's progress; it is
replaced atomically, after the lines it speaks of are on disk.
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import logging
import os
from collections.abc import Generator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from dk_results.contest_replay.timeline import Timeline
from dk_results.services.json_stable import to_compact_json

logger = logging.getLogger(__name__)

# The job's directory in DFS_STATE_DIR.
STATE_DIRNAME = "live_replay"
INDEX_NAME = "index.json"
INDEX_VERSION = 1
LOCK_NAME = "lock"

_CONTEST_FIELDS = ("contest_id", "name", "start_time", "state", "positions_paid", "max_entries", "completed_at")
_PLAYER_FIELDS = ("player_key", "name", "position", "team", "ownership_pct", "fantasy_points", "game_status")
_GAME_FIELDS = ("away", "home", "start_time")
_VIP_FIELDS = ("entry_key", "vip_entry_key", "display_name", "points", "rank", "players_live")


@dataclass
class Tracked:
    """One contest the job follows.

    ``status`` is "open", "cancelled" or "finished" (its finished replay exists). ``last_at`` is the newest
    snapshot its file holds. With ``backfill_after`` set the file is behind, and the stored snapshots after that
    time are still to be read. ``published`` is (``last_at``, ``ends_final``) of the file last uploaded.
    """

    sport: str
    start_time: str
    last_seen: str
    status: Literal["open", "cancelled", "finished"] = "open"
    last_at: str | None = None
    backfill_after: str | None = None
    completed_at: str | None = None
    held: bool = False
    complete: bool = False
    published: list[Any] | None = None
    checked_at: str | None = None

    def follow(self, timeline: Timeline) -> None:
        """Note how far ``timeline``, just read from or added to the file, goes."""
        self.last_at = timeline.last_at
        self.completed_at = timeline.completed_at
        self.held = timeline.partial is not None
        self.complete = timeline.complete


@dataclass
class Index:
    """``cursor`` is the newest snapshot handled; every one from ``since`` to it has been looked at.

    ``failures`` counts the runs that could not use a snapshot, by path.
    """

    since: str | None = None
    cursor: str | None = None
    failures: dict[str, int] = field(default_factory=dict)
    contests: dict[str, Tracked] = field(default_factory=dict)


def _pick(row: Mapping[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    return {name: row[name] for name in names if name in row}


def reduce_snapshot(
    snapshot: Mapping[str, Any], sport: str, payload: Mapping[str, Any], contest: Mapping[str, Any]
) -> dict[str, Any]:
    """``snapshot`` cut down to what a Timeline of ``contest`` reads: one sport, one contest."""
    reduced = _pick(contest, _CONTEST_FIELDS)
    reduced["vip_lineups"] = [_pick(row, _VIP_FIELDS) for row in contest.get("vip_lineups", [])]
    cash_line = (contest.get("live_metrics") or {}).get("cash_line") or {}
    reduced["live_metrics"] = {"cash_line": _pick(cash_line, ("points_cutoff",))}
    distance = (contest.get("metrics") or {}).get("distance_to_cash") or {}
    reduced["metrics"] = {"distance_to_cash": _pick(distance, ("cutoff_points",))}
    return {
        "snapshot_at": snapshot["snapshot_at"],
        "sports": {
            sport: {
                "contests": [reduced],
                "games": [_pick(game, _GAME_FIELDS) for game in payload.get("games", [])],
                "players": [_pick(row, _PLAYER_FIELDS) for row in payload.get("players", [])],
            }
        },
    }


class StateDir:
    """The job's files in ``directory``."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def path(self, contest_id: str) -> Path:
        return self.directory / f"{contest_id}.jsonl"

    def contest_ids(self) -> list[str]:
        return sorted(path.stem for path in self.directory.glob("*.jsonl"))

    def load(self, contest_id: str) -> Timeline:
        """The contest's timeline from its file, empty without one.

        A line cut short or damaged, and every line after it, is removed from the file.
        """
        timeline = Timeline(contest_id)
        path = self.path(contest_id)
        if not path.is_file():
            return timeline
        good = 0
        with path.open("rb") as handle:
            for line in handle:
                try:
                    if not line.endswith(b"\n"):
                        raise ValueError("cut short")
                    timeline.add(json.loads(line))
                except Exception:
                    logger.warning(
                        "live_replay contest_id=%s damaged state, dropping from there", contest_id, exc_info=True
                    )
                    break
                good += len(line)
            else:
                return timeline
        os.truncate(path, good)
        # The bad line may have half changed the timeline, so it is read again from the lines that are left.
        return self.load(contest_id)

    def append(self, contest_id: str, line: Mapping[str, Any]) -> None:
        with self.path(contest_id).open("ab") as handle:
            handle.write(to_compact_json(line).encode("utf-8") + b"\n")
            handle.flush()
            os.fsync(handle.fileno())

    def delete(self, contest_id: str) -> None:
        self.path(contest_id).unlink(missing_ok=True)

    def load_index(self) -> Index:
        """The saved index; an empty one when it is absent or damaged."""
        try:
            body = json.loads((self.directory / INDEX_NAME).read_text(encoding="utf-8"))
            if body.pop("version") != INDEX_VERSION:
                raise ValueError("unknown index version")
            contests = {key: Tracked(**value) for key, value in body.pop("contests").items()}
            return Index(contests=contests, **body)
        except FileNotFoundError:
            return Index()
        except Exception:
            logger.warning("live_replay damaged index, starting a new one", exc_info=True)
            return Index()

    def save_index(self, index: Index) -> None:
        body = {"version": INDEX_VERSION, **dataclasses.asdict(index)}
        temporary = self.directory / f"{INDEX_NAME}.tmp"
        with temporary.open("w", encoding="utf-8") as handle:
            handle.write(to_compact_json(body))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.directory / INDEX_NAME)


def has_replay(directory: Path, contest_id: str) -> bool:
    """Whether the job whose files are in ``directory`` uploaded the contest's live replay, or found its finished
    one. Reads local state only and never raises for it: False when it cannot tell.
    """
    tracked = StateDir(directory).load_index().contests.get(contest_id)
    return tracked is not None and (tracked.published is not None or tracked.status == "finished")


@contextlib.contextmanager
def run_lock(directory: Path) -> Generator[bool]:
    """Hold the job's lock on ``directory``; False when another run holds it. The lock ends with the process."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / LOCK_NAME).open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
