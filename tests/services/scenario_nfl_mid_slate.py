"""NFL mid-slate golden scenario: the quirks prod showed on 2026-10-04, fed through the real collector."""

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


class _NflDraftKings:
    """DraftKings edge stub serving raw payloads: salary CSV, standings CSV rows, leaderboard, VIP scorecards."""

    def __init__(self, standings_rows: list[list[str]], leaderboard: dict[str, Any], scorecards: dict[str, list]):
        self._standings_rows = standings_rows
        self._leaderboard = leaderboard
        self._scorecards = scorecards

    def get_contest_detail(self, dk_id: int, /) -> dict[str, Any]:
        return {}

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        return self._leaderboard

    def get_draftables(self, _draft_group: int, timeout: int | None = None) -> dict[str, Any]:
        return {"draftables": [], "competitions": []}

    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        with open(filename, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["Position", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"])
            for name, (pos, salary, team, status, _own, _fpts) in _NFL_POOL.items():
                writer.writerow(
                    [pos, name, _nfl_draftable_id(name), _NFL_FLEX_ELIGIBLE.get(pos, pos), salary, status, team]
                )

    def download_contest_rows(
        self,
        contest_id: int,
        *,
        timeout: int = 30,
        contest_dir: str | None = None,
    ) -> list[list[str]]:
        return self._standings_rows

    def get_entry(
        self, draft_group: int, entry_key: str, *, timeout: int | None = None, session: requests.Session | None = None
    ) -> dict[str, Any]:
        return {"entries": [{"roster": {"scorecards": self._scorecards[entry_key]}}]}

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


_NFL_FINAL, _NFL_LIVE, _NFL_PREGAME = "Final", "In Progress", "DAL@PHI 08:20PM ET"
_NFL_FLEX_ELIGIBLE = {"RB": "RB/FLEX", "WR": "WR/FLEX", "TE": "TE/FLEX"}
# name -> (position, salary, team, game status, field ownership %, fantasy points)
_NFL_POOL: dict[str, tuple[str, int, str, str, float, float]] = {
    "Josh Allen": ("QB", 7800, "BUF", _NFL_FINAL, 14.0, 21.5),
    "Patrick Mahomes": ("QB", 7600, "KC", _NFL_LIVE, 18.5, 14.2),
    "Jalen Hurts": ("QB", 7300, "PHI", _NFL_PREGAME, 12.0, 0.0),
    "Derrick Henry": ("RB", 7400, "BAL", _NFL_FINAL, 22.0, 25.4),
    "Bijan Robinson": ("RB", 7100, "ATL", _NFL_LIVE, 17.5, 8.1),
    "Saquon Barkley": ("RB", 8000, "PHI", _NFL_PREGAME, 24.0, 0.0),
    "James Cook": ("RB", 6000, "BUF", _NFL_FINAL, 15.0, 11.3),
    "Justin Jefferson": ("WR", 7900, "MIN", _NFL_FINAL, 19.0, 18.7),
    "Ja'Marr Chase": ("WR", 8400, "CIN", _NFL_LIVE, 26.5, 12.2),
    "Puka Nacua": ("WR", 7200, "LAR", _NFL_LIVE, 21.0, 9.4),
    "CeeDee Lamb": ("WR", 8000, "DAL", _NFL_PREGAME, 20.0, 0.0),
    "Ladd McConkey": ("WR", 5400, "LAC", _NFL_LIVE, 6.0, 7.5),
    "Amon-Ra St. Brown": ("WR", 7500, "DET", _NFL_FINAL, 16.0, 14.6),
    "Travis Kelce": ("TE", 5600, "KC", _NFL_LIVE, 13.5, 6.8),
    "Sam LaPorta": ("TE", 4600, "DET", _NFL_FINAL, 9.0, 10.2),
    "Rams": ("DST", 3200, "LAR", _NFL_LIVE, 12.5, 7.0),
    "Jets": ("DST", 2800, "NYJ", _NFL_FINAL, 8.0, 9.0),
    "Eagles": ("DST", 3400, "PHI", _NFL_PREGAME, 15.0, 0.0),
}
_NFL_SLOTS = ("QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST")
# Lineups as names in slot order. Pregame players are hidden (LOCKED) until their game starts.
_NFL_LINEUPS: dict[str, tuple[str, ...]] = {
    # Mostly finished games.
    "A": (
        "Josh Allen",
        "Derrick Henry",
        "James Cook",
        "Justin Jefferson",
        "Ja'Marr Chase",
        "Amon-Ra St. Brown",
        "Sam LaPorta",
        "Puka Nacua",
        "Jets",
    ),
    # Rosters Ladd McConkey, whom no non-cashing lineup does: a tied cashing row miscounted as
    # non-cashing would surface him in the non-cashing tally.
    "T": (
        "Josh Allen",
        "Derrick Henry",
        "James Cook",
        "Justin Jefferson",
        "Ladd McConkey",
        "Amon-Ra St. Brown",
        "Sam LaPorta",
        "Bijan Robinson",
        "Jets",
    ),
    # T with one flex swapped: a different lineup scores differently, so the two tied-top entries never
    # share a lineup with the 420-pmr train.
    "U": (
        "Josh Allen",
        "Derrick Henry",
        "James Cook",
        "Justin Jefferson",
        "Ladd McConkey",
        "Amon-Ra St. Brown",
        "Sam LaPorta",
        "Puka Nacua",
        "Jets",
    ),
    "B": (
        "Patrick Mahomes",
        "Derrick Henry",
        "Bijan Robinson",
        "Justin Jefferson",
        "Ja'Marr Chase",
        "Puka Nacua",
        "Travis Kelce",
        "James Cook",
        "Rams",
    ),
    "C": (
        "Patrick Mahomes",
        "Bijan Robinson",
        "James Cook",
        "Ja'Marr Chase",
        "Puka Nacua",
        "Justin Jefferson",
        "Travis Kelce",
        "Derrick Henry",
        "Rams",
    ),
    "D": (
        "Jalen Hurts",
        "Saquon Barkley",
        "Bijan Robinson",
        "CeeDee Lamb",
        "Ja'Marr Chase",
        "Puka Nacua",
        "Travis Kelce",
        "Sam LaPorta",
        "Eagles",
    ),
    "E": (
        "Josh Allen",
        "Saquon Barkley",
        "Derrick Henry",
        "CeeDee Lamb",
        "Puka Nacua",
        "Amon-Ra St. Brown",
        "Travis Kelce",
        "James Cook",
        "Rams",
    ),
    "F": (
        "Jalen Hurts",
        "Bijan Robinson",
        "James Cook",
        "Ja'Marr Chase",
        "Puka Nacua",
        "Justin Jefferson",
        "Travis Kelce",
        "Derrick Henry",
        "Rams",
    ),
    # Holds every player still in progress that no other VIP does, so each reaches the pool with Scorecard facts.
    "G": (
        "Patrick Mahomes",
        "Derrick Henry",
        "James Cook",
        "Ladd McConkey",
        "Ja'Marr Chase",
        "CeeDee Lamb",
        "Sam LaPorta",
        "Saquon Barkley",
        "Jets",
    ),
}
# DraftKings hands VIP scorecards back with the defense's name padded.
_NFL_PADDED_DST = {"Rams": "Rams ", "Jets": "Jets "}
# (rank, entry, user, pmr, points, lineup). Ties inside the cash line (2, 5) and at it (10), rows out of score
# order, 10 paid positions of 20 entries: 11 rows cash, 9 do not. Ranks 8, 10, 13 and 17 are the tracked VIPs.
_NFL_VIPS = ("EmpireMaker2", "vip_at_line", "vip_below_a", "vip_below_b")
_NFL_ENTRIES = (
    ("2", "e03", "tied_top_b", "300", "170.04", "U"),
    ("1", "e01", "leader", "240", "188.52", "A"),
    ("5", "e07", "triple_c", "420", "152.26", "T"),
    ("2", "e02", "tied_top_a", "300", "170.04", "U"),
    ("4", "e04", "chaser", "360", "165.5", "B"),
    ("10", "e11", "line_b", "510", "128.02", "A"),
    ("5", "e05", "triple_a", "420", "152.26", "T"),
    ("9", "e09", "ninth", "480", "133.5", "B"),
    ("8", "e08", "EmpireMaker2", "480", "141.0", "E"),
    ("10", "e10", "vip_at_line", "510", "128.02", "G"),
    ("5", "e06", "triple_b", "420", "152.26", "T"),
    ("14", "e14", "tied_low_a", "570", "110.5", "C"),
    ("12", "e12", "just_out", "540", "119.76", "C"),
    ("13", "e13", "vip_below_a", "540", "116.0", "D"),
    ("20", "e20", "last", "600", "55.5", "E"),
    ("14", "e15", "tied_low_b", "570", "110.5", "E"),
    ("16", "e16", "sixteenth", "570", "98.0", "B"),
    ("19", "e19", "nineteenth", "600", "70.0", "D"),
    ("17", "e17", "vip_below_b", "600", "92.5", "F"),
    ("18", "e18", "eighteenth", "600", "80.0", "C"),
)
_NFL_STANDINGS_LIMIT = 6
_NFL_NOW = datetime.datetime(2026, 10, 4, 17, 0, tzinfo=datetime.UTC)  # mid-slate: 13:00 in New York
_NFL_CASH_PAYOUTS = {"e10": "50.00", "e11": "50.00"}  # tied at the line: positions 10 and 11 share one $100 payout


def _nfl_draftable_id(name: str) -> str:
    return str(9000 + list(_NFL_POOL).index(name))


def _nfl_lineup_string(lineup: str) -> str:
    tokens = []
    for slot, name in zip(_NFL_SLOTS, _NFL_LINEUPS[lineup], strict=True):
        hidden = _NFL_POOL[name][3] == _NFL_PREGAME
        tokens.append(f"{slot} {'LOCKED' if hidden else name}")
    return " ".join(tokens)


def _nfl_standings_rows() -> list[list[str]]:
    header = ["rank", "entry", "name", "pmr", "points", "lineup", "", "player", "position", "ownership", "fpts"]
    stats = [[name, pool[0], f"{pool[4]}%", str(pool[5])] for name, pool in _NFL_POOL.items()]
    rows = [header]
    for index, (rank, entry, user, pmr, points, lineup) in enumerate(_NFL_ENTRIES):
        rows.append(
            [
                rank,
                entry,
                user,
                pmr,
                points,
                _nfl_lineup_string(lineup),
                "",
                *(stats[index] if index < len(stats) else []),
            ]
        )
    return rows


def _nfl_scorecards(lineup: str) -> list[dict[str, Any]]:
    cards = []
    for slot, name in zip(_NFL_SLOTS, _NFL_LINEUPS[lineup], strict=True):
        _pos, _salary, _team, status, own, fpts = _NFL_POOL[name]
        if status == _NFL_PREGAME:
            cards.append({"rosterPosition": slot, "displayName": "", "score": "", "timeRemaining": "60"})
            continue
        cards.append(
            {
                "rosterPosition": slot,
                "displayName": _NFL_PADDED_DST.get(name, name),
                "draftableId": _nfl_draftable_id(name),
                "statsDescription": f"{fpts} fantasy points",
                "score": fpts,
                "percentDrafted": own,
                "timeRemaining": "0" if status == _NFL_FINAL else "35",
                "projection": {"realTimeProjection": fpts, "pregameProjection": fpts},
            }
        )
    return cards


def _nfl_leaderboard() -> dict[str, Any]:
    paid = [entry for _rank, entry, *_rest in _NFL_ENTRIES if int(entry[1:]) <= 11]
    return {
        "leaderBoard": [
            {
                "entryKey": entry,
                "winnings": [{"payoutType": "CASH", "winningValue": _NFL_CASH_PAYOUTS.get(entry, "100.00")}],
            }
            for entry in paid
        ]
    }


# The scenario's public face, for tests outside the goldens (the feed's synthetic recording).
NFL_MID_SLATE_NOW = _NFL_NOW
NFL_MID_SLATE_VIPS = _NFL_VIPS
NFL_MID_SLATE_STANDINGS_LIMIT = _NFL_STANDINGS_LIMIT


def nfl_mid_slate_dk() -> _NflDraftKings:
    """The scenario's DraftKings stub: salary CSV, standings rows, leaderboard and VIP scorecards."""
    vip_lineups = {entry: lineup for _rank, entry, user, _pmr, _pts, lineup in _NFL_ENTRIES if user in _NFL_VIPS}
    return _NflDraftKings(
        _nfl_standings_rows(),
        _nfl_leaderboard(),
        {entry: _nfl_scorecards(lineup) for entry, lineup in vip_lineups.items()},
    )


def _nfl_mid_slate_bundle() -> SourceBundle:
    """NFL Double Up mid-slate through the real collector, with DraftKings and the contest DB stubbed.

    Quirks (relomy/dk_results#178, #179): VIPs ranked beyond the 6-row standings cut whose rank and PMR
    arrive as strings, a defense named ``"Rams "`` on DraftKings scorecards, hidden (locked) slots, and ties
    inside and at the cash line.
    """
    row = ContestRow(
        dk_id=300400,
        name="NFL $50 Double Up [Single Entry]",
        draft_group=154300,
        positions_paid=10,
        start_date="2026-10-04T13:00:00",
        entry_fee=50,
        entries=20,
        contest_state="live",
        prize_pool=1000,
        max_entries_per_user=1,
    )
    dk = nfl_mid_slate_dk()
    with tempfile.TemporaryDirectory() as salary_dir:
        sources = SnapshotSources(
            dk=dk,
            contest_db=_FakeContestDB(by_id=row),
            now=_NFL_NOW,
            salary_dir=Path(salary_dir),
            vips=tuple(_NFL_VIPS),
        )
        return collect_snapshot(sport="NFL", contest_id=300400, standings_limit=_NFL_STANDINGS_LIMIT, sources=sources)
