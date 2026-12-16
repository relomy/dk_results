import logging
from collections import Counter

from dfs_common.sheets import NumberFormat

from dk_results.analytics.lineup_solver import PulpHighsSolver
from dk_results.analytics.slate import build_slate
from dk_results.domain.contest_standings import parse_contest_standings, players_to_values
from dk_results.domain.dfs_sheet_domain import CellFormat
from dk_results.domain.sport import GolfSport, NBASport, NFLSport, Sport

from .helpers import _salary_rows, _standings_rows


def _solve_persons(standings, positions, only=None):
    sport = type("SlotSport", (Sport,), {"positions": positions})
    players = {k: p for k, p in standings.players.items() if only is None or k == only}
    slate = build_slate(sport, players, standings.slot_listings)
    lineup = PulpHighsSolver().solve(slate, Counter(positions), salary_cap=50000)
    return None if lineup is None else [(c.person, c.slot) for c in lineup]


def test_player_stats_rows_update_ownership():
    salary = _salary_rows()
    salary[1][6] = "NE@NYJ 1:00PM ET"
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["1", "111", "UserA", "0", "120", "QB Tom Brady RB Derrick Henry"],
        ["", "", "", "", "", "", "", "Tom Brady", "QB", "50.00%", "20"],
    ]
    standings = parse_contest_standings(NFLSport, salary, rows, positions_paid=1)
    player = standings.players["Tom Brady"]
    assert player.standings_pos == "QB"
    assert player.ownership == 0.5
    assert player.fpts == 20.0


def test_ownership_sums_and_positions_combine():
    salary = _salary_rows()
    salary[1][6] = "NE@NYJ 1:00PM ET"
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["2", "222", "UserB", "0", "110", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "QB", "40.00%", "20"],
        ["3", "333", "UserC", "0", "100", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "FLEX", "25.00%", "20"],
    ]
    standings = parse_contest_standings(NFLSport, salary, rows, positions_paid=1)
    player = standings.players["Tom Brady"]
    assert player.standings_pos == "QB/FLEX"
    assert player.ownership == 0.65


def test_ownership_exceeds_100_logs_warning(caplog):
    salary = _salary_rows()
    salary[1][6] = "NE@NYJ 1:00PM ET"
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["1", "111", "UserA", "0", "120", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "QB", "80.00%", "20"],
        ["2", "222", "UserB", "0", "110", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "FLEX", "40.00%", "20"],
    ]
    with caplog.at_level(logging.WARNING):
        parse_contest_standings(NFLSport, salary, rows, positions_paid=1)
    assert "Ownership exceeds 100%" in caplog.text
    assert "Tom Brady" in caplog.text


def test_standings_pos_does_not_affect_optimizer_pos():
    salary = _salary_rows()
    salary[1][6] = "NE@NYJ 1:00PM ET"
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["1", "111", "UserA", "0", "120", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "QB", "40.00%", "20"],
        ["2", "222", "UserB", "0", "110", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "FLEX", "25.00%", "20"],
    ]
    standings = parse_contest_standings(NFLSport, salary, rows, positions_paid=1)
    tom = standings.players["Tom Brady"]
    assert tom.standings_pos == "QB/FLEX"
    assert tom.pos == "QB"
    assert _solve_persons(standings, ("QB",), only="Tom Brady") == [("Tom Brady", "QB")]
    # The FLEX seen in standings must not make him FLEX-eligible to the optimizer.
    assert _solve_persons(standings, ("FLEX",), only="Tom Brady") is None


def test_nba_dual_position_player():
    salary = [
        ["Position", "ID", "Name", "ID2", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"],
        ["PG/SG", "", "Combo Guard", "", "PG/SG/G/UTIL", "7000", "AAA@BBB 7:00PM ET", "AAA", ""],
    ]
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["1", "111", "UserA", "0", "120", "PG Combo Guard", "", "Combo Guard", "PG", "40.00%", "20"],
        ["2", "222", "UserB", "0", "110", "SG Combo Guard", "", "Combo Guard", "SG", "20.00%", "20"],
    ]
    standings = parse_contest_standings(NBASport, salary, rows, positions_paid=1)
    combo = standings.players["Combo Guard"]
    assert combo.pos == "PG/SG"
    assert combo.standings_pos == "PG/SG"
    values, _format_plan = players_to_values(standings.players, "NBA")
    combo_row = next(r for r in values if r[1] == "Combo Guard")
    assert combo_row[0] == "PG/SG"
    assert _solve_persons(standings, ("PG",)) == [("Combo Guard", "PG")]
    assert _solve_persons(standings, ("SG",)) == [("Combo Guard", "SG")]


def test_players_to_values_filters_zero_ownership():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    standings.players["Tom Brady"].ownership = 0.5
    standings.players["Derrick Henry"].ownership = 0.0
    values, _format_plan = players_to_values(standings.players, "NFL")
    names = [r[1] for r in values]
    assert "Tom Brady" in names
    assert "Derrick Henry" not in names


def test_players_to_values_sorted_by_ownership():
    salary = _salary_rows()
    salary[1][6] = "NE@NYJ 1:00PM ET"
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["2", "222", "UserB", "0", "110", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "QB", "40.00%", "20"],
        ["3", "333", "UserC", "0", "100", "QB Tom Brady RB Derrick Henry", "", "Tom Brady", "FLEX", "25.00%", "20"],
    ]
    standings = parse_contest_standings(NFLSport, salary, rows, positions_paid=1)
    values, _format_plan = players_to_values(standings.players, "NFL")
    tom = next(r for r in values if r[1] == "Tom Brady")
    assert tom[0] == "QB"


def test_players_to_values_format_plan_tags_salary_column():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    standings.players["Tom Brady"].ownership = 0.5
    standings.players["Derrick Henry"].ownership = 0.5
    values, format_plan = players_to_values(standings.players, "NFL")

    assert len(values) == 2
    # Player.writeable for non-PGA sports: [pos, name, team, matchup, salary, own, fpts, value]
    assert format_plan == [
        CellFormat(row=0, col=5, number_format=NumberFormat.PERCENT),
        CellFormat(row=0, col=4, number_format=NumberFormat.CURRENCY),
        CellFormat(row=0, col=6, number_format=NumberFormat.DECIMAL(1)),
        CellFormat(row=0, col=7, number_format=NumberFormat.DECIMAL(1)),
        CellFormat(row=1, col=5, number_format=NumberFormat.PERCENT),
        CellFormat(row=1, col=4, number_format=NumberFormat.CURRENCY),
        CellFormat(row=1, col=6, number_format=NumberFormat.DECIMAL(1)),
        CellFormat(row=1, col=7, number_format=NumberFormat.DECIMAL(1)),
    ]


def test_players_to_values_format_plan_uses_pga_salary_column():
    salary_rows = [
        ["Position", "ID", "Name", "ID2", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"],
        ["G", "", "Golfer One", "", "G", "9000", "PGA Tour", "PGA", ""],
    ]
    standings_rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str", "", "Player", "Roster Position", "%Drafted", "FPTS"],
        ["1", "111", "UserA", "0", "100", "G Golfer One", "", "Golfer One", "G", "50.00%", "80"],
    ]

    standings = parse_contest_standings(GolfSport, salary_rows, standings_rows, positions_paid=1)
    values, format_plan = players_to_values(standings.players, "PGA")

    assert values[0][2] == 9000
    # Player.writeable for PGA/GOLF: [pos, name, salary, own, fpts] — no Value column.
    assert format_plan == [
        CellFormat(row=0, col=3, number_format=NumberFormat.PERCENT),
        CellFormat(row=0, col=2, number_format=NumberFormat.CURRENCY),
        CellFormat(row=0, col=4, number_format=NumberFormat.DECIMAL(1)),
    ]
