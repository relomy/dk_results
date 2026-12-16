"""Lineup slots report the pool player's stats, including slots held under another label or price."""

import pytest

from dk_results.analytics.contest_metrics import remaining_ownership
from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBAShowdownSport, NFLShowdownSport, NFLSport
from dk_results.services.snapshot_v3 import sections

from .helpers import _nba_showdown_salary, _salary_rows, _showdown_salary_with_dst


def _with_game_info(salary: list[list[str]], game_info: str) -> list[list[str]]:
    return [salary[0], *[[*row[:6], game_info, *row[7:]] for row in salary[1:]]]


def _stats_rows(lineup: str, *stat_rows: list[str]) -> list[list[str]]:
    header = [
        "rank",
        "player_id",
        "name",
        "pmr",
        "pts",
        "lineup_str",
        "",
        "Player",
        "Roster Position",
        "%Drafted",
        "FPTS",
    ]
    return [
        header,
        ["1", "1", "VIP", "5", "100", lineup, *stat_rows[0]],
        *[["", "", "", "", "", "", *r] for r in stat_rows[1:]],
    ]


def _vip_slots(standings):
    lineupobj = standings.vip_list[0].lineupobj
    assert lineupobj is not None
    return lineupobj.lineup


def _view(slot):
    return (slot.pos, slot.name, slot.salary, slot.ownership, slot.fpts, slot.value, slot.matchup_info)


def test_classic_flex_slot_reports_pool_stats():
    salary = _with_game_info(_salary_rows(), "NE@NYJ 1:00PM ET")
    flex = "QB Tom Brady RB Derrick Henry FLEX Justin Jefferson TE Travis Kelce"
    rows = _stats_rows(
        flex,
        ["", "Justin Jefferson", "FLEX", "60.00%", "30"],
        ["", "Tom Brady", "QB", "20.00%", "10"],
        ["", "Derrick Henry", "RB", "15.00%", "8"],
        ["", "Travis Kelce", "TE", "25.00%", "9"],
    )
    standings = parse_contest_standings(NFLSport, salary, rows, positions_paid=1, vips=["VIP"])
    slots = {slot.pos: slot for slot in _vip_slots(standings)}
    assert _view(slots["FLEX"]) == ("FLEX", "Justin Jefferson", 9000, 0.6, 30.0, 30 / 9, "at NE")
    assert _view(slots["QB"]) == ("QB", "Tom Brady", 7000, 0.2, 10.0, 10 / 7, "vs. NYJ")
    assert remaining_ownership(_vip_slots(standings)) == pytest.approx(60 + 20 + 15 + 25)


def test_nfl_showdown_slots_report_pool_stats_and_the_captain_listing_salary():
    rows = _stats_rows(
        "CPT Josh Allen FLEX Lions ",
        ["", "Josh Allen", "CPT", "60.00%", "30"],
        ["", "Josh Allen", "FLEX", "10.00%", "30"],
        ["", "Lions", "FLEX", "40.00%", "12"],
    )
    standings = parse_contest_standings(
        NFLShowdownSport,
        _with_game_info(_showdown_salary_with_dst(), "BUF@DET 1:00PM ET"),
        rows,
        positions_paid=1,
        vips=["VIP"],
    )
    captain, flex = _vip_slots(standings)
    # Person-level stats: ownership sums the CPT and FLEX rows; the CPT multiplier is not applied.
    assert captain.salary == 17100
    assert (captain.pos, captain.ownership, captain.fpts) == ("CPT", pytest.approx(0.7), 30.0)
    assert (flex.pos, flex.salary, flex.ownership, flex.fpts) == ("FLEX", 3400, 0.4, 12.0)


def test_nba_showdown_slots_report_pool_stats_and_the_captain_listing_salary():
    rows = _stats_rows(
        "CPT Victor Wembanyama UTIL Jayson Tatum ",
        ["", "Victor Wembanyama", "CPT", "50.00%", "50"],
        ["", "Victor Wembanyama", "UTIL", "20.00%", "50"],
        ["", "Jayson Tatum", "UTIL", "30.00%", "20"],
    )
    standings = parse_contest_standings(
        NBAShowdownSport,
        _with_game_info(_nba_showdown_salary(), "SAS@BOS 7:00PM ET"),
        rows,
        positions_paid=1,
        vips=["VIP"],
    )
    captain, util = _vip_slots(standings)
    assert captain.salary == 19500
    assert (captain.pos, captain.ownership, captain.fpts) == ("CPT", pytest.approx(0.7), 50.0)
    assert (util.pos, util.salary, util.ownership, util.fpts) == ("UTIL", 11200, 0.3, 20.0)


def test_nba_showdown_standings_report_ownership_remaining_summed_across_roles():
    rows = _stats_rows(
        "CPT Victor Wembanyama UTIL Jayson Tatum ",
        ["", "Victor Wembanyama", "CPT", "50.00%", "50"],
        ["", "Victor Wembanyama", "UTIL", "20.00%", "50"],
        ["", "Jayson Tatum", "UTIL", "30.00%", "20"],
    )
    standings = parse_contest_standings(
        NBAShowdownSport,
        _with_game_info(_nba_showdown_salary(), "SAS@BOS 7:00PM ET"),
        rows,
        positions_paid=1,
        vips=["VIP"],
    )
    (row,) = sections.build_standings_rows(
        standings, leaderboard_payout_by_entry={}, vip_lookup={"VIP"}, vip_points_by_entry={}
    )
    assert row["ownership_remaining_total_pct"] == pytest.approx(100.0)


def test_captain_slot_fpts_is_base_points_while_the_pool_row_matches():
    rows = _stats_rows(
        "CPT Josh Allen FLEX Lions ",
        ["", "Josh Allen", "CPT", "60.00%", "38.62"],
        ["", "Lions", "FLEX", "40.00%", "12"],
    )
    standings = parse_contest_standings(
        NFLShowdownSport,
        _with_game_info(_showdown_salary_with_dst(), "BUF@DET 1:00PM ET"),
        rows,
        positions_paid=1,
        vips=["VIP"],
    )
    captain, _ = _vip_slots(standings)
    assert captain.fpts == pytest.approx(25.75)
    assert captain.fpts == standings.players["Josh Allen"].fpts
