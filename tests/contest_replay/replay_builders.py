"""Synthetic stored snapshots for the replay tests: invented players and VIPs, never captured ones."""

from __future__ import annotations

import copy
import datetime
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from dk_results.contest_replay import LIST_KEY, LOCK_NAME, ContestRecord, Report, publish_replays
from dk_results.feed.object_store import ObjectStoreError

START = datetime.datetime(2026, 12, 13, 18, 0, tzinfo=datetime.UTC)
NOW = datetime.datetime(2026, 12, 16, 12, 0, tzinfo=datetime.UTC)
FIVE = datetime.timedelta(minutes=5)
# Where runs that don't care take the list's lock.
LIST_LOCK = Path(tempfile.gettempdir()) / "replay_tests" / LOCK_NAME

# key: (name, position, team, ownership_pct)
PLAYERS = {
    "qb": ("Ada Quill", "QB", "CIN", 40.0),
    "rb": ("Bo Ridge", "RB", "CIN", 25.0),
    "wr": ("Cy Wren", "WR", "PIT", 30.0),
    "te": ("Di Thorn", "TE", "PIT", 10.0),
    "k": ("Ed Kite", "K", "PIT", 5.0),
}


def iso(moment: datetime.datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class MemoryStore:
    """An in-memory object store; a key in ``broken`` fails to read, or to upload, and one in ``unwritable`` only to
    upload. ``reads`` lists every read.

    With ``crash_after_upload`` set the process dies once a compact upload is stored.
    """

    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.broken: set[str] = set()
        self.unwritable: set[str] = set()
        # Replay files uploaded, and how many times the list of replays was.
        self.uploaded: list[str] = []
        self.list_uploads = 0
        self.reads: list[str] = []
        self.listings: list[str] = []
        self.crash_after_upload = False

    def get_json(self, key: str) -> dict[str, Any] | None:
        self.reads.append(key)
        if key in self.broken:
            raise ObjectStoreError(f"Failed to read object {key}")
        return copy.deepcopy(self.objects.get(key))

    def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
        self.objects[key] = copy.deepcopy(body)

    def put_compact_json(self, key: str, body: dict[str, Any]) -> None:
        if key in self.broken | self.unwritable:
            raise ObjectStoreError(f"Failed to write object {key}")
        if key == LIST_KEY:
            self.list_uploads += 1
        else:
            self.uploaded.append(key)
        self.put_json(key, body)
        if self.crash_after_upload and key != LIST_KEY:
            raise KeyboardInterrupt

    def list_keys(self, prefix: str) -> list[str]:
        self.listings.append(prefix)
        if prefix in self.broken:
            raise ObjectStoreError(f"Failed to list objects under {prefix}")
        return sorted(key for key in self.objects if key.startswith(prefix))

    def add_snapshot(self, at: datetime.datetime, sports: dict[str, dict[str, Any]]) -> str:
        """Store a snapshot and list it in its day's manifest; returns its key."""
        key = f"snapshots/live-{iso(at).replace(':', '-')}.json"
        self.objects[key] = {"schema_version": 3, "snapshot_at": iso(at), "sports": sports}
        manifest = self.objects.setdefault(f"manifest/{iso(at)[:10]}.json", {"snapshots": []})
        manifest["snapshots"].append({"path": key, "snapshot_at": iso(at), "sports_present": sorted(sports)})
        return key


def slots(*picks: tuple[str, str | None]) -> list[dict[str, Any]]:
    """``players_live`` rows from (slot, player key) pairs; a None key is a hidden player."""
    rows: list[dict[str, Any]] = []
    for slot, key in picks:
        if key is None:
            rows.append({"slot": slot, "player_name": "LOCKED \N{LOCK}", "is_locked": True})
        else:
            rows.append({"slot": slot, "player_name": PLAYERS[key][0], "player_key": key})
    return rows


def vip(entry_key: str, points: float, players_live: list[dict[str, Any]], rank: int = 1) -> dict[str, Any]:
    return {
        "entry_key": entry_key,
        "display_name": f"vip_{entry_key}",
        "points": float(points),
        "rank": rank,
        "players_live": players_live,
    }


def sport(
    *,
    contest_id: str = "100",
    cash: float | None = 50.0,
    vips: Sequence[dict[str, Any]] = (),
    points: Mapping[str, float] | None = None,
    state: str = "live",
    game_status: str = "In Progress",
    start: datetime.datetime = START,
    max_entries: int | None = None,
) -> dict[str, Any]:
    """One sport payload of a snapshot with one contest."""
    scored = points or {}
    contest: dict[str, Any] = {
        "contest_id": contest_id,
        "name": "Synthetic Showdown",
        "start_time": iso(start),
        "state": state,
        "positions_paid": 10,
        "max_entries": max_entries,
        "vip_lineups": list(vips),
    }
    if cash is not None:
        contest["live_metrics"] = {"cash_line": {"points_cutoff": cash}}
    if state == "completed":
        contest["completed_at"] = iso(START + datetime.timedelta(hours=4))
        game_status = "Final"
    return {
        "contests": [contest],
        "games": [{"away": "CIN", "home": "PIT", "start_time": iso(START)}],
        "players": [
            {
                "player_key": key,
                "name": name,
                "position": position,
                "team": team,
                "ownership_pct": ownership,
                "fantasy_points": float(scored.get(key, 0)),
                "game_status": game_status,
            }
            for key, (name, position, team, ownership) in PLAYERS.items()
        ],
    }


def run(
    store: MemoryStore, *, now: datetime.datetime = NOW, completed: dict[str, str] | None = None, **kwargs
) -> Report:
    def record_of(contest_id: str) -> ContestRecord:
        return ContestRecord((completed or {}).get(contest_id))

    # Most tests use a few snapshots; the minimum has its own test.
    kwargs.setdefault("min_steps", 1)
    kwargs.setdefault("list_lock", LIST_LOCK)
    return publish_replays(store, record_of, now, **kwargs)
