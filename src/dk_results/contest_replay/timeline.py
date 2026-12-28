"""Collect one contest's history from its snapshots, fed one at a time in time order."""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from dk_results.contest_replay.models import PlayerStatus
from dk_results.domain.game_status import classify_game_status
from dk_results.domain.sport import Sport, get_sport
from dk_results.services.snapshot_v3.normalize import is_locked_snapshot_slot, to_float, to_int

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
    status: PlayerStatus | None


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


def status_of(game_status: Any) -> PlayerStatus | None:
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


def _multiplier(sport: type[Sport], slot: str) -> float:
    value = float(sport.slot_multiplier(slot))
    return int(value) if value.is_integer() else value


def _slots(rows: list[Mapping[str, Any]], sport: type[Sport]) -> tuple[Slot, ...]:
    return tuple(
        Slot(
            row["slot"],
            None if is_locked_snapshot_slot(row) else row.get("player_key"),
            _multiplier(sport, row["slot"]),
        )
        for row in rows
    )


def _is_full(step: Step) -> bool:
    """Whether a completed snapshot's step has a cash line and, where it has VIPs, their points."""
    has_points = not step.vips or any(vip.points is not None for vip in step.vips.values())
    return step.cash_points is not None and has_points


@dataclass
class Timeline:
    """The steps of one contest. Feed it snapshots oldest first, then call ``finish``.

    The contest's start is the one the newest snapshot gives. ``steps`` are those from it on; ``taken`` keeps
    the earlier ones too, as a start that moved later can move back.

    It stops at the first completed snapshot that has a cash line and, where it has VIPs, their points. A
    completed snapshot lacking them is held back, and used only if no later one has them.
    """

    contest_id: str
    sport: str = ""
    name: str = ""
    start_time: str = ""
    paid_places: int | None = None
    # As in the newest snapshot taken in.
    max_entries: int | None = None
    completed_at: str | None = None
    ends_final: bool = False
    complete: bool = False
    partial: Step | None = None
    # The contest's previous stored snapshot, whether or not it became a step, and a gap still to be marked.
    last_at: str | None = None
    gap_pending: bool = False
    steps: list[Step] = field(default_factory=list)
    taken: list[Step] = field(default_factory=list)
    players: dict[str, PlayerInfo] = field(default_factory=dict)
    vip_names: dict[str, str] = field(default_factory=dict)

    def add(self, snapshot: Mapping[str, Any]) -> bool:
        """Take ``snapshot`` in; False when it lacks the contest, is no newer, or the timeline is complete."""
        if self.complete:
            return False
        found = find_contest(snapshot, self.contest_id)
        if found is None:
            return False
        sport, payload, contest = found
        at = snapshot["snapshot_at"]
        if self.last_at is not None and parse_time(at) <= parse_time(self.last_at):
            return False
        self._move_start(contest["start_time"])
        gap = self.gap_pending or (self.last_at is not None and parse_time(at) - parse_time(self.last_at) > GAP)
        self.last_at = at
        self.sport = sport
        self.name = contest["name"]
        self.max_entries = to_int(contest.get("max_entries"))
        self.paid_places = contest.get("positions_paid", self.paid_places)
        self.completed_at = contest.get("completed_at", self.completed_at)
        step = Step(
            at=at,
            cash_points=_cash_points(contest),
            gap_before=bool(self.taken) and gap,
            players=self._pool(payload),
            vips=self._vips(contest, get_sport(sport) or Sport),
        )
        self._take(step, contest.get("state") == "completed")
        return True

    def _move_start(self, start_time: str) -> None:
        if start_time == self.start_time:
            return
        self.start_time = start_time
        self.steps = []
        for step in self.taken:
            self._show(step)

    def _show(self, step: Step) -> None:
        if parse_time(step.at) >= parse_time(self.start_time):
            self.steps.append(step if self.steps else replace(step, gap_before=False))

    def _append(self, step: Step) -> None:
        self.taken.append(step)
        self._show(step)

    def vip_keys(self) -> list[str]:
        """The VIPs to publish: all but those seen only in steps before the start."""
        shown = [*self.steps, *([self.partial] if self.partial is not None else [])]
        present = {key for step in shown for key in step.vips}
        early = {key for step in self.taken for key in step.vips} - present
        return [key for key in self.vip_names if key not in early]

    def _take(self, step: Step, completed: bool) -> None:
        if completed and not _is_full(step):
            self.partial = self.partial or step
            self.gap_pending = step.gap_before
            return
        self._append(step)
        self.gap_pending = False
        if completed:
            self.complete = self.ends_final = True

    def finish(self) -> None:
        """Take the held-back completed snapshot when no full one followed it."""
        if not self.complete and self.partial is not None:
            self._append(self.partial)
            self.partial = None
            self.ends_final = True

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

    def _vips(self, contest: Mapping[str, Any], sport: type[Sport]) -> dict[str, VipState]:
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
                to_float(row.get("points")), to_int(row.get("rank")), _slots(slot_rows, sport) if slot_rows else None
            )
        return vips
