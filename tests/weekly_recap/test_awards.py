"""Each award's rule, skipped awards and one award per result."""

import pytest

from dk_results.weekly_recap import Kind, Player, build_recap


def _awards(recap):
    return {award.kind: award for award in recap.awards}


def test_best_lineup_is_the_best_finish_nobody_outside_the_group_played(contest, others):
    copied = contest([("ana_test", 99, "PG Shared"), *others(1, 99, "PG Shared"), *others(8, 10)], paid=5, dk_id=1)
    own = contest([*others(2, 99), ("bo_test", 90, "PG Own"), *others(7, 10)], paid=5, dk_id=2)

    award = _awards(build_recap([copied, own]))[Kind.BEST_LINEUP]

    assert (award.result.friends, award.result.rank, award.result.field_size) == (("bo_test",), 3, 10)


def test_most_copied_needs_ten_entries_outside_the_group(contest, others):
    nine = contest([("ana_test", 50, "PG Nine"), *others(9, 50, "PG Nine")], paid=5, dk_id=1)
    ten = contest([("bo_test", 50, "PG Ten"), *others(10, 50, "PG Ten")], paid=5, dk_id=2)

    assert Kind.MOST_COPIED not in _awards(build_recap([nine]))
    assert _awards(build_recap([nine, ten]))[Kind.MOST_COPIED].result.friends == ("bo_test",)


def test_sweatiest_cash_and_closest_miss_are_the_smallest_margins(contest, others):
    wide = contest([("ana_test", 60, "PG A"), *others(1, 60), ("bo_test", 40, "PG B")], paid=2, dk_id=1)
    tight = contest([*others(1, 90), ("cy_test", 50.25, "PG C"), ("di_test", 49, "PG D")], paid=2, dk_id=2)
    # A third contest keeps Best lineup from taking cy_test's result.
    best = contest([("ana_test", 99, "PG Top"), *others(9, 10)], paid=5, dk_id=3)

    awards = _awards(build_recap([wide, tight, best]))

    sweat, miss = awards[Kind.SWEATIEST_CASH], awards[Kind.CLOSEST_MISS]
    assert (sweat.result.friends, sweat.margin) == (("cy_test",), 1.25)
    assert (miss.result.friends, miss.margin) == (("di_test",), 1.25)


def test_cashed_is_the_lowest_return_below_the_entry(contest, others):
    quarter = contest([("ana_test", 50, "PG A"), *others(7, 50), *others(2, 10)], paid=1, dk_id=1)
    half = contest([("bo_test", 50, "PG B"), *others(3, 50), *others(2, 10)], paid=1, dk_id=2)
    # Take the two smaller-is-better awards elsewhere so both results are still free.
    own = contest([("cy_test", 99, "PG C"), *others(9, 10)], paid=5, dk_id=3)

    award = _awards(build_recap([half, quarter, own]))[Kind.CASHED]

    assert award.result.friends == ("ana_test",)


def test_a_result_wins_one_award_and_the_next_best_takes_the_second(contest, others):
    first = contest([("ana_test", 99, "PG A"), *others(1, 98), *others(3, 10)], paid=1, dk_id=1)
    second = contest([("bo_test", 99, "PG B"), *others(1, 90), *others(8, 10)], paid=1, dk_id=2)

    awards = _awards(build_recap([first, second]))

    # ana_test has the smallest margin (1), but bo_test has the better finish and takes Best lineup.
    assert awards[Kind.BEST_LINEUP].result.friends == ("bo_test",)
    assert awards[Kind.SWEATIEST_CASH].result.friends == ("ana_test",)


def test_an_award_with_no_match_is_skipped_and_the_top_line_counts_entries(contest, others):
    entries = [("ana_test", 5, "PG A"), ("bo_test", 5, "PG A"), *others(3, 90)]

    recap = build_recap([contest(entries, paid=2)])

    assert recap is not None
    assert (recap.entries, recap.cashed, recap.ahead) == (2, 0, 0)
    assert [award.kind for award in recap.awards] == [Kind.CLOSEST_MISS]


def test_no_entries_make_no_recap():
    assert build_recap([]) is None


_PLAYERS = [("Both", "PG", 40.0), ("Lone Pick", "PG", 30.0), ("Lone Scrub", "PG", 1.0), ("Group Pick", "PG", 20.0)]
_LONE = "PG Both PG Lone Pick PG Lone Scrub"
_SHARED = "PG Both PG Group Pick"


def _lone_wolf(contest, others, *, lone_points, shared_points):
    # Ten copies of the shared lineup send it to Most copied only when another contest offers fewer.
    entries = [
        ("ana_test", lone_points, _LONE),
        ("bo_test", shared_points, _SHARED),
        ("cy_test", shared_points, _SHARED),
        *others(2, 95),
        *others(4, 10),
    ]
    return contest(entries, paid=3, players=_PLAYERS)


def _decoys(contest, others):
    """Contests that take the earlier awards, leaving the lone wolf's two results free."""
    return [
        contest([("di_test", 100, "PG Best"), *others(199, 10)], paid=100, dk_id=8),
        contest([("di_test", 50, "PG Crowd"), *others(20, 50, "PG Crowd")], paid=10, dk_id=9),
        contest([("di_test", 60.01, "PG Sweat"), *others(1, 70), *others(1, 60)], paid=2, dk_id=10),
        contest([("di_test", 59.99, "PG Miss"), *others(2, 60)], paid=2, dk_id=11),
    ]


def test_a_winning_lone_wolf_names_the_best_player_only_they_had(contest, others):
    week = [_lone_wolf(contest, others, lone_points=99, shared_points=50), *_decoys(contest, others)]

    award = _awards(build_recap(week))[Kind.LONE_WOLF]

    assert (award.result.friends, award.group.friends) == (("ana_test",), ("bo_test", "cy_test"))
    assert award.player == Player("Lone Pick", 30.0)


def test_a_losing_lone_wolf_names_the_best_player_they_left_out(contest, others):
    week = [_lone_wolf(contest, others, lone_points=50, shared_points=99), *_decoys(contest, others)]

    award = _awards(build_recap(week))[Kind.LONE_WOLF]

    assert award.player == Player("Group Pick", 20.0)


def test_lone_wolf_uses_up_both_results(contest, others):
    # The shared result would also be "Cashed": 0.5 back, tied over the last paid place.
    entries = [
        ("ana_test", 99, _LONE),
        ("bo_test", 50, _SHARED),
        ("cy_test", 50, _SHARED),
        *others(1, 95),
        *others(6, 50),
    ]
    week = [contest(entries, paid=4, players=_PLAYERS), *_decoys(contest, others)]

    kinds = _awards(build_recap(week))

    assert kinds[Kind.LONE_WOLF].group.returned < 1
    assert Kind.CASHED not in kinds


def test_lone_wolf_needs_two_friends_against_one_and_one_side_losing(contest, others):
    one_each = contest([("ana_test", 99, "PG A"), ("bo_test", 10, "PG B"), *others(2, 50)], paid=2, dk_id=1)
    both_ahead = contest(
        [("ana_test", 99, "PG A"), ("bo_test", 98, "PG B"), ("cy_test", 98, "PG B"), *others(2, 5)], paid=3, dk_id=2
    )

    assert Kind.LONE_WOLF not in _awards(build_recap([one_each, both_ahead]))


def test_entries_with_no_lineup_count_but_win_nothing(contest, others):
    entries = [("ana_test", 0, ""), ("bo_test", 0, ""), ("cy_test", 99, "PG A"), *others(3, 50)]

    recap = build_recap([contest(entries, paid=2)])

    assert recap is not None
    assert (recap.entries, recap.cashed) == (3, 1)
    assert [award.result.friends for award in recap.awards] == [("cy_test",)]


@pytest.mark.parametrize(("lone_score", "captain"), [(99, "Alpha"), (10, "Beta")])
def test_lone_wolf_names_the_captain_when_only_the_captain_differs(contest, others, lone_score, captain):
    shared_score = 10 if lone_score == 99 else 99
    entries = [
        ("ana_test", lone_score, "CPT Alpha FLEX Beta"),
        ("bo_test", shared_score, "CPT Beta FLEX Alpha"),
        ("cy_test", shared_score, "CPT Beta FLEX Alpha"),
        *others(2, 50),
    ]
    decoys = [
        contest([("di_test", 100, "PG Best"), *others(199, 10)], paid=100, dk_id=2),
        contest([("di_test", 60.01, "PG Sweat"), *others(1, 70), *others(1, 60)], paid=2, dk_id=3),
        contest([("di_test", 59.99, "PG Miss"), *others(2, 60)], paid=2, dk_id=4),
    ]
    paid = 1 if lone_score == 99 else 2

    recap = build_recap([contest(entries, paid=paid, sport="NFLShowdown"), *decoys])

    assert recap is not None
    [lone_wolf] = [award for award in recap.awards if award.kind == Kind.LONE_WOLF]
    assert lone_wolf.player == Player(captain, None, captain=True)


def test_lone_wolf_finds_a_defense_saved_with_a_trailing_space(contest, others):
    players = [("Seahawks ", "DST", 24.0), ("Crowd Back", "RB", 8.0), ("Lone Back", "RB", 3.0)]
    entries = [
        ("ana_test", 99, "DST Seahawks  RB Lone Back"),
        ("bo_test", 10, "DST Bears  RB Crowd Back"),
        ("cy_test", 10, "DST Bears  RB Crowd Back"),
        *others(2, 50),
    ]
    decoys = [
        contest([("di_test", 100, "RB Best"), *others(199, 10)], paid=100, sport="NFL", dk_id=2),
        contest([("di_test", 60.01, "RB Sweat"), *others(1, 70), *others(1, 60)], paid=2, sport="NFL", dk_id=3),
        contest([("di_test", 59.99, "RB Miss"), *others(2, 60)], paid=2, sport="NFL", dk_id=4),
    ]

    recap = build_recap([contest(entries, paid=1, sport="NFL", players=players), *decoys])

    assert recap is not None
    [lone_wolf] = [award for award in recap.awards if award.kind == Kind.LONE_WOLF]
    assert lone_wolf.player == Player("Seahawks", 24.0)
