"""Pool points are base points: standings rows from real DraftKings Showdown exports."""

import json

import pytest

from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBAShowdownSport, NFLShowdownSport, NFLSport
from dk_results.services.snapshot_v3 import sections

_HEADER = ["Position", "Name + ID", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"]
_STATS_HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup", "", "Player"]
_STATS_HEADER += ["Roster Position", "%Drafted", "FPTS"]


def _salary(*names: str, slots: tuple[str, ...]) -> list[list[str]]:
    rows = [_HEADER]
    for index, name in enumerate(names):
        for offset, slot in enumerate(slots):
            salary = "5000" if slot in ("FLEX", "UTIL") else "7500"
            ident = str(index * 10 + offset)
            rows.append(["WR", f"{name} ({ident})", name, ident, slot, salary, "Final", "AAA", "10"])
    return rows


def _standings(*stat_rows: tuple[str, str, str, str]) -> list[list[str]]:
    rows = [_STATS_HEADER]
    for index, (name, slot, drafted, fpts) in enumerate(stat_rows):
        lead = ["1", "1", "VIP", "0", "100", ""] if index == 0 else [""] * 6
        rows.append([*lead, "", name, slot, drafted, fpts])
    return rows


def _pool(sport, slots, *stat_rows):
    names = tuple(dict.fromkeys(row[0] for row in stat_rows))
    return parse_contest_standings(sport, _salary(*names, slots=slots), _standings(*stat_rows)).players


NFL_SLOTS = ("CPT", "FLEX")
NBA_SLOTS = ("CPT", "UTIL")


def test_nfl_showdown_pool_uses_the_flex_row_and_sums_ownership():
    pool = _pool(
        NFLShowdownSport,
        NFL_SLOTS,
        ("Jakobi Meyers", "FLEX", "69.21%", "23.8"),
        ("Jakobi Meyers", "CPT", "14.71%", "35.7"),
    )
    meyers = pool["Jakobi Meyers"]
    assert meyers.fpts == pytest.approx(23.8)
    assert meyers.ownership == pytest.approx(0.8392)
    assert meyers.value == pytest.approx(23.8 / 5)


def test_nba_showdown_pool_uses_the_util_row():
    pool = _pool(
        NBAShowdownSport,
        NBA_SLOTS,
        ("Carter Bryant", "UTIL", "78.02%", "15.25"),
        ("Carter Bryant", "CPT", "1.10%", "22.88"),
    )
    assert pool["Carter Bryant"].fpts == pytest.approx(15.25)


def test_row_order_does_not_change_the_pool_points():
    pool = _pool(
        NBAShowdownSport,
        NBA_SLOTS,
        ("Carter Bryant", "CPT", "1.10%", "22.88"),
        ("Carter Bryant", "UTIL", "78.02%", "15.25"),
    )
    assert pool["Carter Bryant"].fpts == pytest.approx(15.25)


@pytest.mark.parametrize(
    ("name", "drafted", "captain", "base"),
    [("Kenneth Walker III", "7.36%", "12.15", 8.1), ("Patrick Mahomes", "93.19%", "13.95", 9.3)],
)
def test_captain_only_pool_player_gets_the_recovered_base_points(name, drafted, captain, base):
    pool = _pool(NFLShowdownSport, NFL_SLOTS, (name, "CPT", drafted, captain))
    assert pool[name].fpts == pytest.approx(base)
    assert pool[name].value == pytest.approx(base / 5)


def test_nba_captain_only_pool_player_gets_base_points_from_a_real_captain_score():
    # Real finished NBA Showdown 198689267: the Captain Scorecard score 76.5 is 1.5 x the stat line's 51.
    pool = _pool(NBAShowdownSport, NBA_SLOTS, ("Captain Only", "CPT", "3.00%", "76.5"))
    assert pool["Captain Only"].fpts == pytest.approx(51)
    assert pool["Captain Only"].value == pytest.approx(51 / 5)


def test_classic_sport_points_are_unchanged():
    # Trimmed from tests/feed/recorded_run/standings_0011.csv.
    pool = _pool(NFLSport, ("WR/FLEX",), ("Carnell Tate", "WR", "81.94%", "13.4"))
    assert pool["Carnell Tate"].fpts == 13.4
    assert pool["Carnell Tate"].ownership == pytest.approx(0.8194)


def test_published_captain_only_fantasy_points_serialize_as_a_json_number():
    standings = parse_contest_standings(
        NFLShowdownSport,
        _salary("Captain Only", slots=NFL_SLOTS),
        _standings(("Captain Only", "CPT", "2.00%", "38.62")),
    )
    (row,) = sections.build_players(standings)
    assert isinstance(row["fantasy_points"], float)
    assert '"fantasy_points": 25.75' in json.dumps(row)
    assert json.loads(json.dumps(row))["fantasy_points"] == 25.75
