"""NBA Showdown golden scenario: Captain and UTIL listings of one player, fed through the real collector."""

from __future__ import annotations

import csv
import datetime
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import requests

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.ports import SnapshotSources
from tests.services.conftest import _FakeContestDB

_CAPTAIN = "CPT"
_STATUS = "In Progress"
# name -> (position, UTIL salary, team, field ownership %, UTIL fantasy points). The Captain listing costs 1.5 times.
_POOL: dict[str, tuple[str, int, str, float, float]] = {
    "Victor Wembanyama": ("F", 11000, "SAS", 62.0, 54.5),
    "Jayson Tatum": ("F", 10400, "BOS", 55.0, 47.25),
    "De'Aaron Fox": ("G", 9200, "SAS", 31.0, 38.0),
    "Jaylen Brown": ("G", 8800, "BOS", 44.0, 35.5),
    "Derrick White": ("G", 6000, "BOS", 48.0, 29.75),
    "Keldon Johnson": ("F", 4000, "SAS", 37.0, 18.0),
    "Harrison Barnes": ("F", 3000, "SAS", 22.0, 12.5),
    # In play like the rest, but in no lineup, so no Scorecard carries its stats.
    "Unheld Bench": ("F", 2000, "BOS", 3.0, 4.0),
}
_UTIL_SLOTS = ("UTIL",) * 5
# The Captain share within a player's field ownership %; a player not listed has no Captain stats row.
_CAPTAIN_OWN = {"Victor Wembanyama": 12.0, "Jayson Tatum": 20.0, "De'Aaron Fox": 9.0}
# Lineups as (Captain, five UTIL). Fox is held only as Captain by a VIP, so his pool row's Scorecard
# facts come from his Captain listing alone; Wembanyama is a VIP's Captain and another VIP's UTIL.
_LINEUPS: dict[str, tuple[str, ...]] = {
    "W": (
        "Victor Wembanyama",
        "Jayson Tatum",
        "Jaylen Brown",
        "Derrick White",
        "Keldon Johnson",
        "Harrison Barnes",
    ),
    "F": ("De'Aaron Fox", "Victor Wembanyama", "Jayson Tatum", "Derrick White", "Keldon Johnson", "Harrison Barnes"),
    "T": ("Jayson Tatum", "Victor Wembanyama", "De'Aaron Fox", "Derrick White", "Keldon Johnson", "Harrison Barnes"),
}
_VIPS = ("captain_wemby", "captain_fox")
# (rank, entry, user, pmr, points, lineup); three of six entries cash. The last two tie on one lineup, a train.
_ENTRIES = (
    ("1", "s1", "captain_wemby", "0", "250.25", "W"),
    ("2", "s2", "tatum_stack", "0", "241.5", "T"),
    ("3", "s3", "captain_fox", "0", "220.0", "F"),
    ("4", "s4", "fourth", "0", "212.75", "T"),
    ("5", "s5", "fifth", "0", "205.0", "F"),
    ("5", "s6", "sixth", "0", "205.0", "F"),
)
_PAID_ENTRIES = ("s1", "s2", "s3")
_NOW = datetime.datetime(2026, 12, 12, 5, 0, tzinfo=datetime.UTC)


def _draftable_id(name: str, slot: str) -> str:
    return str((7100 if slot == _CAPTAIN else 7200) + list(_POOL).index(name))


def _salary(name: str, slot: str) -> int:
    util_salary = _POOL[name][1]
    return util_salary * 3 // 2 if slot == _CAPTAIN else util_salary


def _lineup_slots(lineup: str) -> list[tuple[str, str]]:
    return list(zip((_CAPTAIN, *_UTIL_SLOTS), _LINEUPS[lineup], strict=True))


def _stats_rows() -> list[list[str]]:
    """A UTIL stats row per player, and a Captain row at 1.5 times the points for those captained."""
    util = [[name, "UTIL", f"{pool[3] - _CAPTAIN_OWN.get(name, 0.0)}%", str(pool[4])] for name, pool in _POOL.items()]
    return util + [[name, _CAPTAIN, f"{own}%", str(_POOL[name][4] * 1.5)] for name, own in _CAPTAIN_OWN.items()]


class _ShowdownDraftKings:
    """DraftKings edge stub serving the Showdown salary CSV, standings rows, leaderboard and VIP Scorecards."""

    def get_contest_detail(self, dk_id: int, /) -> dict[str, Any]:
        return {}

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        cash = [{"payoutType": "CASH", "winningValue": "20.00"}]
        return {"leaderBoard": [{"entryKey": entry, "winnings": cash} for entry in _PAID_ENTRIES]}

    def get_draftables(self, _draft_group: int, timeout: int | None = None) -> dict[str, Any]:
        clock = [{"typeId": 8, "value": "4"}, {"typeId": 10, "value": "0"}, {"typeId": 11, "value": "0"}]
        game = {
            "competitionId": 7300,
            "sport": "NBA",
            "homeTeam": {"abbreviation": "BOS"},
            "awayTeam": {"abbreviation": "SAS"},
            "competitionState": "Live",
            "competitionAttributes": clock,
            "startTime": "2026-12-12T00:30:00.0000000Z",
        }
        return {"draftables": [], "competitions": [game]}

    def download_salary_csv(self, _sport: str, _draft_group: int, path: str) -> None:
        """Every player listed twice, Captain row first, as DraftKings exports a Showdown salary file."""
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Position", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"])
            for name, (pos, _salary_util, team, _own, _fpts) in _POOL.items():
                for slot in (_CAPTAIN, "UTIL"):
                    writer.writerow([pos, name, _draftable_id(name, slot), slot, _salary(name, slot), _STATUS, team])

    def download_contest_rows(
        self,
        contest_id: int,
        /,
        *,
        timeout: int = 30,
        contest_dir: str | None = None,
    ) -> list[list[str]]:
        header = ["rank", "entry", "name", "pmr", "points", "lineup", "", "player", "position", "ownership", "fpts"]
        stats = _stats_rows()
        rows = [header]
        for index, (rank, entry, user, pmr, points, lineup) in enumerate(_ENTRIES):
            lineup_str = " ".join(f"{slot} {name}" for slot, name in _lineup_slots(lineup))
            rows.append([rank, entry, user, pmr, points, lineup_str, "", *(stats[index] if index < len(stats) else [])])
        rows.extend(["", "", "", "", "", "", "", *row] for row in stats[len(_ENTRIES) :])
        return rows

    def get_entry(
        self, draft_group: int, entry_key: str, *, timeout: int | None = None, session: requests.Session | None = None
    ) -> dict[str, Any]:
        lineup = next(lineup for _rank, entry, *_rest, lineup in _ENTRIES if entry == entry_key)
        return {
            "entries": [{"roster": {"scorecards": [_scorecard(slot, name) for slot, name in _lineup_slots(lineup)]}}]
        }

    def clone_auth_to(self, target_session: requests.Session) -> None:
        return None

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        raise AssertionError("single requests only")


def _scorecard(slot: str, name: str) -> dict[str, Any]:
    """A Scorecard row. A Captain's points and projection are 1.5 times and it has a value icon; none reach the pool."""
    _pos, _salary_util, _team, own, fpts = _POOL[name]
    multiplier = 1.5 if slot == _CAPTAIN else 1.0
    return {
        "rosterPosition": slot,
        "displayName": name,
        "draftableId": _draftable_id(name, slot),
        "salary": _salary(name, slot),
        "statsDescription": f"{slot} {fpts} fantasy points",
        "score": fpts * multiplier,
        "percentDrafted": own,
        "timeRemaining": 0,
        "timeRemainingUnit": "PMR",
        "projection": {
            "realTimeProjection": fpts * multiplier,
            "pregameProjection": fpts,
            "valueIcon": "fire" if slot == _CAPTAIN else "",
        },
    }


def _nba_showdown_bundle() -> SourceBundle:
    """NBA Showdown with its game in progress, through the real collector with DraftKings and the contest DB stubbed.

    Each VIP's Captain slot carries the Captain listing's salary. De'Aaron Fox is held only as a Captain,
    so his pool row gains that Scorecard's stats and time remaining but not its points, projection or
    value icon (#388). Every player is in play: all but Unheld Bench are held by a tracked VIP and carry
    stats, and Unheld Bench carries none and is not warned about (#421).
    """
    row = ContestRow(
        dk_id=300600,
        name="NBA Showdown $10 Double Up",
        draft_group=154600,
        positions_paid=3,
        start_date="2026-12-12T00:30:00",
        entry_fee=10,
        entries=6,
        contest_state="live",
        prize_pool=60,
        max_entries_per_user=1,
    )
    with tempfile.TemporaryDirectory() as salary_dir:
        sources = SnapshotSources(
            dk=_ShowdownDraftKings(),
            contest_db=_FakeContestDB(by_id=row),
            now=_NOW,
            salary_dir=Path(salary_dir),
            vips=_VIPS,
        )
        return collect_snapshot(sport="NBAShowdown", contest_id=300600, sources=sources)
