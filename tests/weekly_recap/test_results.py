"""What an entry got back, and when two lineups are the same."""

import datetime
from fractions import Fraction

from dk_results.domain.sport import require_sport
from dk_results.weekly_recap import ContestInfo, read_contest


def test_entries_tied_across_the_last_paid_place_split_what_is_left(contest, others):
    entries = [*others(1, 90), ("ana_test", 80, "PG Alpha"), *others(3, 80), *others(2, 70)]

    [result] = contest(entries, paid=3).results

    # Two paid places left (2nd and 3rd) for four entries tied at 2nd.
    assert (result.rank, result.tied, result.returned, result.cashed) == (2, 4, Fraction(1), True)


def test_a_paid_entry_clear_of_the_line_doubles_and_an_unpaid_one_gets_nothing(contest, others):
    entries = [("ana_test", 90, "PG Alpha"), *others(1, 80), ("bo_test", 70, "PG Beta")]

    results = {r.friends[0]: r.returned for r in contest(entries, paid=2).results}

    assert results == {"ana_test": Fraction(2), "bo_test": Fraction(0)}


def test_friends_with_the_same_players_share_a_result_whatever_the_order_or_accents(contest, others):
    entries = [
        ("Ana_Test (1/3)", 90, "PG José Alpha SG Beta"),
        ("bo_test", 90, "SG Beta PG  Jose Alpha"),
        *others(2, 90, "PG Jose Alpha SG Beta"),
        *others(2, 10),
    ]

    [result] = contest(entries, paid=4).results

    assert result.friends == ("ana_test", "bo_test")
    assert result.lineup == frozenset({("PG", "Jose Alpha"), ("SG", "Beta")})
    assert result.others == 2


def test_the_same_players_with_another_captain_are_another_lineup(contest, others):
    entries = [("ana_test", 90, "CPT Alpha FLEX Beta"), ("bo_test", 80, "CPT Beta FLEX Alpha"), *others(2, 10)]

    results = contest(entries, paid=2, sport="NFLShowdown").results

    assert sorted(r.captain for r in results) == ["Alpha", "Beta"]


def test_entries_with_no_lineup_copied_no_one(contest, others):
    entries = [*others(2, 50), ("ana_test", 0, ""), ("stranger", 0, "")]

    [result] = contest(entries, paid=1).results

    assert result.others == 0


def test_player_points_come_from_the_non_captain_row_else_the_captain_base(contest, others):
    players = [("Alpha", "CPT", 30.0), ("Alpha", "FLEX", 20.0), ("Beta", "CPT", 15.0)]
    entries = [("ana_test", 90, "CPT Alpha FLEX Beta"), *others(3, 10)]

    parsed = contest(entries, paid=2, sport="NFLShowdown", players=players)

    assert parsed.player_points == {"Alpha": 20.0, "Beta": 10.0}


def test_a_contest_without_the_group_is_left_out(standings, others):
    info = ContestInfo(1, require_sport("NBA"), "NBA", datetime.datetime(2027, 1, 5), 1)

    assert read_contest(info, standings(others(2, 10), (), "0"), {"ana_test": "Ana"}) is None
