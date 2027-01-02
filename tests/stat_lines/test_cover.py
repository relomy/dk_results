"""Picking the fewest entries that reach the players no VIP holds."""

from __future__ import annotations

from dk_results.stat_lines.cover import pick_extra_entries


def _lineups(contest, lineups: dict[str, list[str]]):
    """``contest`` with these non-VIP entries (entry key -> players) instead of its own."""
    players = sorted({name for names in lineups.values() for name in names})
    contest.others = {str(3000 + i): name for i, name in enumerate(players)}
    contest.lineups = lineups


def test_the_fewest_entries_are_picked(contest, run):
    _lineups(
        contest,
        {"1": ["Ann One"], "2": ["Bo Two"], "3": ["Ann One", "Bo Two"], "4": ["Ann One", "Bo Two"]},
    )

    standings = run(contest, 0, stat_lines=False).standings

    assert pick_extra_entries(standings, cap=14) == ["3"]


def test_a_cap_below_the_cover_favors_the_most_owned(contest, run):
    _lineups(contest, {"1": ["Ann One", "Bo Two"], "2": ["Cy Six"]})
    contest.owned = {"Cy Six": 40.0, "Ann One": 2.0, "Bo Two": 2.0}

    standings = run(contest, 0, stat_lines=False).standings

    assert pick_extra_entries(standings, cap=14) == ["1", "2"]
    assert pick_extra_entries(standings, cap=1) == ["2"]
