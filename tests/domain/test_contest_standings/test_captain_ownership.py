"""Published Captain ownership: the share of entries that used a player as Captain."""

import pytest

from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBAShowdownSport, NFLShowdownSport, PGAShowdownSport
from dk_results.services.snapshot_v3 import sections

_HEADER = ["Position", "Name + ID", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"]
_STATS_HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup", "", "Player"]
_STATS_HEADER += ["Roster Position", "%Drafted", "FPTS"]


def _published(sport, slots: tuple[str, ...], names: tuple[str, ...], *stat_rows: tuple[str, str, str, str]):
    """The published pool rows by name, for a salary file listing ``names`` in every one of ``slots``."""
    salary = [_HEADER]
    for index, name in enumerate(names):
        for offset, slot in enumerate(slots):
            ident = str(index * 10 + offset)
            salary.append(["WR", f"{name} ({ident})", name, ident, slot, "5000", "Final", "AAA", "10"])
    standings = [_STATS_HEADER, ["1", "1", "VIP", "0", "100", ""]]
    standings += [[""] * 7 + [name, slot, drafted, fpts] for name, slot, drafted, fpts in stat_rows]
    results = parse_contest_standings(sport, salary, standings)
    return {row["name"]: row for row in sections.build_players(results)}


@pytest.mark.parametrize(("sport", "flex"), [(NFLShowdownSport, "FLEX"), (NBAShowdownSport, "UTIL")])
def test_captain_share_is_published_apart_from_the_total(sport, flex):
    rows = _published(
        sport,
        ("CPT", flex),
        ("Both", "Captain Only", "Flex Only", "Unused"),
        ("Both", flex, "69.21%", "23.8"),
        ("Both", "CPT", "14.71%", "35.7"),
        ("Captain Only", "CPT", "2.00%", "15"),
        ("Flex Only", flex, "40.00%", "10"),
    )
    assert rows["Both"]["captain_ownership_pct"] == pytest.approx(14.71)
    assert rows["Both"]["ownership_pct"] == pytest.approx(83.92)
    assert rows["Captain Only"]["captain_ownership_pct"] == pytest.approx(2.0)
    assert rows["Captain Only"]["ownership_pct"] == pytest.approx(2.0)
    assert rows["Flex Only"]["captain_ownership_pct"] == 0.0
    assert rows["Unused"]["captain_ownership_pct"] == 0.0


def test_no_captain_slot_omits_the_field():
    rows = _published(
        PGAShowdownSport,
        ("G",),
        ("Golfer", "Unused"),
        ("Golfer", "G", "40.00%", "10"),
    )
    assert set(rows) == {"Golfer", "Unused"}
    assert all("captain_ownership_pct" not in row for row in rows.values())


def test_no_ownership_yet_omits_the_field():
    rows = _published(NFLShowdownSport, ("CPT", "FLEX"), ("Player",))
    assert "captain_ownership_pct" not in rows["Player"]
