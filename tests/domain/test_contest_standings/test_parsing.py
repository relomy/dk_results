import pytest

from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NFLSport

from .helpers import _salary_rows, _standings_rows, _tied_standings_rows


def test_parse_produces_players_and_users():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    assert "Tom Brady" in standings.players
    assert len(standings.users) == 2


def test_parse_accepts_salary_rows_with_additional_columns():
    salary_rows = [
        [
            "Position",
            "Name + ID",
            "Name",
            "ID",
            "Roster Position",
            "Salary",
            "Game Info",
            "TeamAbbrev",
            "AvgPointsPerGame",
            "Status",
            "Starting",
        ],
        [
            "QB",
            "Tom Brady (123)",
            "Tom Brady",
            "123",
            "QB",
            "7000",
            "NE@NYJ",
            "NE",
            "10",
            "",
            "YES",
        ],
    ]

    standings_rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "CashUser", "0", "150", "QB Tom Brady"],
    ]

    standings = parse_contest_standings(NFLSport, salary_rows, standings_rows, positions_paid=1)

    assert standings.players["Tom Brady"].salary == 7000


def test_parse_accepts_salary_csv_with_utf8_bom():
    salary_rows = _salary_rows()
    salary_rows[0][0] = "\ufeffPosition"

    standings = parse_contest_standings(NFLSport, salary_rows, _standings_rows(), positions_paid=1)

    assert "Tom Brady" in standings.players


def test_parse_reports_all_missing_salary_columns():
    salary_rows = [["Position"], ["QB"]]

    with pytest.raises(ValueError, match="missing required columns") as exc_info:
        parse_contest_standings(NFLSport, salary_rows, _standings_rows(), positions_paid=1)

    message = str(exc_info.value)
    assert "name" in message
    assert "roster position" in message
    assert "salary" in message
    assert "game info" in message
    assert "team" in message


def test_parse_accepts_iterables():
    standings = parse_contest_standings(NFLSport, iter(_salary_rows()), iter(_standings_rows()), positions_paid=1)
    assert "Tom Brady" in standings.players
    assert len(standings.users) == 2


def test_cash_line_resolved_from_positions_paid():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    assert standings.min_rank == 1
    assert standings.min_cash_pts == 150.0
    assert standings.positions_paid == 1


def test_positions_paid_coerced_from_string():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid="1")
    assert standings.positions_paid == 1
    assert standings.min_rank == 1
    assert standings.min_cash_pts == 150.0


def test_no_cash_line_when_positions_paid_none():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=None)
    assert standings.min_rank == 0
    assert standings.min_cash_pts == 1000.0


def test_blank_points_row_does_not_crash():
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "CashUser", "0", "", "QB Tom Brady RB Derrick Henry WR Justin Jefferson TE Travis Kelce"],
    ]
    standings = parse_contest_standings(NFLSport, _salary_rows(), rows, positions_paid=10)
    assert len(standings.users) == 1
    assert standings.min_rank == 0


def test_invalid_rank_and_points_are_retained_as_unresolved_values():
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["not-a-rank", "111", "UserA", "0", "not-points", "QB Tom Brady"],
    ]

    standings = parse_contest_standings(NFLSport, _salary_rows(), rows, positions_paid=1)

    assert standings.users[0].rank is None
    assert standings.users[0].pts is None
    assert standings.min_rank == 0


def test_vip_detection():
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "vip_user", "0", "150", "QB Tom Brady RB Derrick Henry WR Justin Jefferson TE Travis Kelce"],
        ["2", "222", "other_user", "10", "120", "QB Tom Brady RB Derrick Henry WR Justin Jefferson TE Travis Kelce"],
    ]
    standings = parse_contest_standings(NFLSport, _salary_rows(), rows, positions_paid=1, vips=["vip_user"])
    assert [u.name for u in standings.vip_list] == ["vip_user"]


def test_empty_vip_list_when_no_vips():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    assert standings.vip_list == []


def test_non_cashing_stats():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    assert standings.non_cashing_users == 1
    assert standings.non_cashing_avg_pmr > 0


def test_non_cashing_is_decided_by_rank_alone_so_ties_and_out_of_order_rows_still_cash():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _tied_standings_rows(), positions_paid=4)

    assert standings.non_cashing_users == 2
    assert standings.non_cashing_avg_pmr == 15.0
    assert standings.non_cashing_players == {"Derrick Henry": 2}


def test_cash_line_is_last_paid_position_regardless_of_ties_and_row_order():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _tied_standings_rows(), positions_paid=4)

    assert (standings.min_rank, standings.min_cash_pts) == (4, 80.0)


def test_locked_slots_are_not_added_to_non_cashing_player_stats():
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "CashUser", "0", "150", "QB LOCKED RB Derrick Henry"],
        ["2", "222", "NonCashUser", "15", "120", "QB LOCKED RB Derrick Henry"],
    ]

    standings = parse_contest_standings(NFLSport, _salary_rows(), rows, positions_paid=1)

    assert standings.non_cashing_players == {"Derrick Henry": 1}


def test_blank_core_rows_skipped():
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "UserA", "0", "120", "QB Tom Brady RB Derrick Henry"],
        ["", "", "", "", "", ""],
        ["", " ", " ", "", "", "   "],
    ]
    standings = parse_contest_standings(NFLSport, _salary_rows(), rows, positions_paid=1)
    assert len(standings.users) == 1
    assert standings.users[0].name == "UserA"


_TALLY_SPORTS = ["NFL", "NFLShowdown", "NFLAfternoon", "CFB", "NBA", "NBAShowdown", "MLB"]


def _tally_case(sport, second_status):
    """Salary and standings where one entry cashes and one holds a live and a second player."""
    first, second = sport.positions[0], sport.positions[1]
    header = ["Position", "ID", "Name", "ID2", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"]
    salary = [
        header,
        [first, "", "Live Guy", "", first, "5000", "In Progress", "AAA", ""],
        [second, "", "Other Guy", "", second, "5000", second_status, "BBB", ""],
    ]
    rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "CashUser", "0", "150", f"{first} Live Guy"],
        ["2", "222", "NonCashUser", "15", "120", f"{first} Live Guy {second} Other Guy"],
    ]
    return salary, rows


@pytest.mark.parametrize("sport_name", _TALLY_SPORTS)
def test_non_cashing_tally_is_produced_for_every_included_sport(sport_name):
    from dk_results.domain.sport import get_sport_choices

    sport = next(s for s in get_sport_choices().values() if s.name == sport_name)
    salary, rows = _tally_case(sport, "Final")

    standings = parse_contest_standings(sport, salary, rows, positions_paid=1)

    assert standings.non_cashing_players == {"Live Guy": 1}


@pytest.mark.parametrize("finished", ["Final", "Postponed", "Cancelled", "Canceled"])
def test_finished_games_including_postponed_and_cancelled_are_not_remaining(finished):
    from dk_results.domain.sport import MLBSport

    salary, rows = _tally_case(MLBSport, finished)

    standings = parse_contest_standings(MLBSport, salary, rows, positions_paid=1)

    assert standings.non_cashing_players == {"Live Guy": 1}


def test_golf_has_no_non_cashing_tally():
    from dk_results.domain.sport import GolfSport

    salary, rows = _tally_case(GolfSport, "Masters")

    standings = parse_contest_standings(GolfSport, salary, rows, positions_paid=1)

    assert standings.non_cashing_players == {}
