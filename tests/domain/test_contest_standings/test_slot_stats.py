"""Lineup slots report the pool player's stats, including slots held under another label or price."""

from dk_results.analytics.contest_metrics import remaining_ownership
from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBAShowdownSport, NFLShowdownSport, NFLSport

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


def _assert_slots_match_pool(standings, expected_copied_positions: set[str]):
    slots = _vip_slots(standings)
    copied = set()
    for slot in slots:
        pool = standings.players[slot.name]
        assert slot.ownership == pool.ownership > 0
        assert slot.fpts == pool.fpts > 0
        assert slot.value == pool.value
        assert slot.matchup_info == pool.matchup_info
        if slot is not pool:
            copied.add(slot.pos)
    assert copied == expected_copied_positions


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
    _assert_slots_match_pool(standings, {"FLEX"})
    assert remaining_ownership(_vip_slots(standings)) > 0


def test_nfl_showdown_captain_slot_reports_pool_stats():
    rows = _stats_rows(
        "CPT Josh Allen FLEX Lions ",
        ["", "Josh Allen", "CPT", "60.00%", "30"],
        ["", "Lions", "FLEX", "40.00%", "12"],
    )
    standings = parse_contest_standings(
        NFLShowdownSport,
        _with_game_info(_showdown_salary_with_dst(), "BUF@DET 1:00PM ET"),
        rows,
        positions_paid=1,
        vips=["VIP"],
    )
    _assert_slots_match_pool(standings, {"CPT", "FLEX"})


def test_nba_showdown_slots_report_pool_stats():
    rows = _stats_rows(
        "CPT Victor Wembanyama UTIL Jayson Tatum ",
        ["", "Victor Wembanyama", "CPT", "70.00%", "50"],
        ["", "Jayson Tatum", "UTIL", "30.00%", "20"],
    )
    standings = parse_contest_standings(
        NBAShowdownSport,
        _with_game_info(_nba_showdown_salary(), "SAS@BOS 7:00PM ET"),
        rows,
        positions_paid=1,
        vips=["VIP"],
    )
    _assert_slots_match_pool(standings, {"CPT", "UTIL"})
