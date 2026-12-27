"""Collect one contest's history from its snapshots, fed one at a time in time order."""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from dk_results.domain.game_status import classify_game_status
from dk_results.services.snapshot_v3.normalize import to_float, to_int

CAPTAIN_SLOT = "CPT"
CAPTAIN_MULTIPLIER = 1.5
GAP = datetime.timedelta(minutes=12)


@dataclass(frozen=True)
class Slot:
    slot: str
    player_key: str | None
    multiplier: float


@dataclass(frozen=True)
class VipState:
    points: float | None
    rank: int | None
    slots: tuple[Slot, ...] | None


@dataclass(frozen=True)
class PlayerState:
    points: float | None
    status: str | None


@dataclass
class PlayerInfo:
    name: str
    position: str | None = None
    team: str | None = None
    ownership_pct: float | None = None
    game_start: str | None = None


@dataclass(frozen=True)
class Step:
    at: str
    cash_points: float | None
    gap_before: bool
    players: Mapping[str, PlayerState]
    vips: Mapping[str, VipState]


def parse_time(value: str) -> datetime.datetime:
    parsed = datetime.datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.UTC)


def status_of(game_status: Any) -> str | None:
    """ "upcoming", "live", "final" or None for a player's Game status text."""
    status = classify_game_status(game_status)
    if status.remaining is None:
        return None
    if not status.remaining:
        return "final"
    return "live" if status.in_play else "upcoming"


def find_contest(snapshot: Mapping[str, Any], contest_id: str) -> tuple[str, Mapping[str, Any], Mapping] | None:
    """(sport, sport payload, contest) of ``contest_id`` in ``snapshot``, else None."""
    for sport, payload in snapshot["sports"].items():
        for contest in payload.get("contests", []):
            if contest.get("contest_id") == contest_id:
                return sport, payload, contest
    return None


def _cash_points(contest: Mapping[str, Any]) -> float | None:
    line = (contest.get("live_metrics") or {}).get("cash_line") or {}
    value = line.get("points_cutoff")
    if value is None:
        value = ((contest.get("metrics") or {}).get("distance_to_cash") or {}).get("cutoff_points")
    return to_float(value)


def _slots(rows: list[Mapping[str, Any]]) -> tuple[Slot, ...]:
    return tuple(
        Slot(
            row["slot"],
            None if row.get("is_locked") else row.get("player_key"),
            CAPTAIN_MULTIPLIER if row["slot"] == CAPTAIN_SLOT else 1,
        )
        for row in rows
    )


@dataclass
class Timeline:
    """The steps of one contest. Feed it snapshots oldest first; it stops at the first completed one."""

    contest_id: str
    sport: str = ""
    name: str = ""
    start_time: str = ""
    paid_places: int | None = None
    completed_at: str | None = None
    ends_final: bool = False
    steps: list[Step] = field(default_factory=list)
    players: dict[str, PlayerInfo] = field(default_factory=dict)
    vip_names: dict[str, str] = field(default_factory=dict)

    def add(self, snapshot: Mapping[str, Any]) -> None:
        if self.ends_final:
            return
        found = find_contest(snapshot, self.contest_id)
        if found is None:
            return
        sport, payload, contest = found
        at = snapshot["snapshot_at"]
        if self.steps and parse_time(at) <= parse_time(self.steps[-1].at):
            return
        self.sport = sport
        self.name = contest["name"]
        self.start_time = contest["start_time"]
        self.paid_places = contest.get("positions_paid", self.paid_places)
        self.completed_at = contest.get("completed_at", self.completed_at)
        self.ends_final = contest.get("state") == "completed"
        self.steps.append(
            Step(
                at=at,
                cash_points=_cash_points(contest),
                gap_before=bool(self.steps) and parse_time(at) - parse_time(self.steps[-1].at) > GAP,
                players=self._pool(payload),
                vips=self._vips(contest),
            )
        )

    def _pool(self, payload: Mapping[str, Any]) -> dict[str, PlayerState]:
        starts = {
            team: game["start_time"] for game in payload.get("games", []) for team in (game["away"], game["home"])
        }
        states: dict[str, PlayerState] = {}
        for row in payload.get("players", []):
            key = row.get("player_key")
            if key is None:
                continue
            info = self.players.setdefault(key, PlayerInfo(row["name"]))
            info.position = row.get("position") or info.position
            info.team = row.get("team") or info.team
            ownership = to_float(row.get("ownership_pct"))
            info.ownership_pct = info.ownership_pct if ownership is None else ownership
            info.game_start = starts.get(row.get("team"), info.game_start)
            states[key] = PlayerState(to_float(row.get("fantasy_points")), status_of(row.get("game_status")))
        return states

    def _vips(self, contest: Mapping[str, Any]) -> dict[str, VipState]:
        vips: dict[str, VipState] = {}
        for row in contest.get("vip_lineups", []):
            key = row.get("entry_key") or row.get("vip_entry_key") or row.get("display_name")
            if not key:
                continue
            self.vip_names[key] = row.get("display_name") or self.vip_names.get(key, "")
            slot_rows = row.get("players_live")
            for slot_row in slot_rows or []:
                if player_key := slot_row.get("player_key"):
                    self.players.setdefault(player_key, PlayerInfo(slot_row["player_name"]))
            vips[key] = VipState(
                to_float(row.get("points")), to_int(row.get("rank")), _slots(slot_rows) if slot_rows else None
            )
        return vips
