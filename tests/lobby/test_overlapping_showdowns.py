"""Which NFL Showdowns the Draft Group Filter tracks when games overlap (ADR-0023)."""

import logging

import pytest

from dk_results.domain.sport import NFLShowdownSport
from dk_results.lobby.draft_group_filter import select_draft_groups
from dk_results.lobby.showdown_overlap import started_games

# The NFL Showdown draft groups of the 2026-12-25 lobby (issue #460).
LOBBY_2026_12_25 = (
    (158539, "2026-12-25 13:00", "GB @ CHI", False),
    (158540, "2026-12-25 16:30", "BUF @ DEN", False),
    (158541, "2026-12-25 20:15", "LAR @ SEA", True),
    (158542, "2026-12-26 16:30", "CIN @ IND", False),
    (158543, "2026-12-26 20:00", "WAS @ MIN", True),
    (158544, "2026-12-27 13:00", "CAR @ PIT", True),
    (158545, "2026-12-27 13:00", "TB @ ATL", False),
    (158546, "2026-12-27 13:00", "ARI @ NO", False),
    (158547, "2026-12-27 13:00", "LAC @ MIA", False),
    (158548, "2026-12-27 13:00", "NE @ NYJ", False),
    (158549, "2026-12-27 13:00", "CLE @ BAL", False),
    (158550, "2026-12-27 16:05", "TEN @ LV", False),
    (158551, "2026-12-27 16:25", "SF @ KC", True),
    (158552, "2026-12-27 20:20", "JAX @ DAL", True),
    (158553, "2026-12-28 20:15", "NYG @ DET", True),
)


@pytest.fixture
def tracked(showdown_group, showdown_contest):
    """Filter a lobby of ``(id, start, game, featured)`` rows, with ``started`` ones only in the live lobby."""

    def run(rows, *, started=(), stored=()):
        groups = [showdown_group(dg, start, game, featured=featured) for dg, start, game, featured in rows]
        live = [
            showdown_contest(dg * 10 + n, dg, start, 16, game=game) for dg, start, game, _ in started for n in range(2)
        ]
        return select_draft_groups(
            groups, NFLShowdownSport, started=started_games(live, 96), stored_draft_groups=set(stored)
        ).eligible

    return run


def test_christmas_week_lobby_tracks_every_game_that_overlaps_no_other(tracked):
    assert tracked(LOBBY_2026_12_25) == [158539, 158540, 158541, 158542, 158543, 158552, 158553]


@pytest.mark.parametrize("started_count", range(1, len(LOBBY_2026_12_25)))
def test_a_result_does_not_change_as_games_start(tracked, started_count):
    started, upcoming = LOBBY_2026_12_25[:started_count], LOBBY_2026_12_25[started_count:]
    upcoming_ids = {row[0] for row in upcoming}

    assert tracked(upcoming, started=started) == [dg for dg in tracked(LOBBY_2026_12_25) if dg in upcoming_ids]


def test_2026_10_18_sunday_lobby_keeps_morning_and_night_only(tracked):
    """The Featured rows and SEA @ LAR are recorded; the untagged 1:00 PM row is reconstructed (it was not saved)."""
    rows = [
        (154948, "2026-10-18 09:30", "HOU vs JAX", True),
        (154949, "2026-10-18 13:00", "CHI @ ATL", True),
        (154950, "2026-10-18 13:00", "NE @ NYJ", False),
        (154955, "2026-10-18 16:05", "SEA @ LAR", False),
        (154957, "2026-10-18 16:25", "BUF @ LV", True),
        (154959, "2026-10-18 20:20", "DAL @ GB", True),
    ]

    assert tracked(rows) == [154948, 154959]


@pytest.mark.parametrize(
    ("second_start", "expected"),
    [
        pytest.param("16:15", [1, 2], id="3h15-apart-kept"),
        pytest.param("16:14", [], id="3h14-apart-overlap"),
    ],
)
def test_overlap_boundary(tracked, second_start, expected):
    rows = [(1, "2026-12-27 13:00", "AA @ BB", True), (2, f"2026-12-27 {second_start}", "CC @ DD", True)]

    assert tracked(rows) == expected


def test_lone_game_is_tracked_at_any_time_of_day_without_the_featured_tag(tracked):
    rows = [(1, "2026-12-24 00:05", "AA @ BB", False), (2, "2026-12-25 15:00", "CC @ DD", False)]

    assert tracked(rows) == [1, 2]


EARLY, LATE = "2026-12-28 19:15", "2026-12-28 21:15"


@pytest.mark.parametrize(
    ("games", "expected"),
    [
        pytest.param([(EARLY, True), (LATE, False)], [1], id="early-featured"),
        pytest.param([(EARLY, False), (LATE, True)], [2], id="late-featured"),
        pytest.param([(EARLY, True), (LATE, True)], [1], id="both-featured-keeps-earliest"),
        pytest.param([(EARLY, False), (LATE, False)], [], id="none-featured"),
        pytest.param([(EARLY, True), (EARLY, False)], [1], id="same-minute-one-featured"),
        pytest.param([(EARLY, True), (EARLY, True)], [], id="same-minute-both-featured"),
        pytest.param([(EARLY, True), (EARLY, True), (LATE, True)], [], id="tied-earliest-keeps-none"),
        pytest.param([("2026-12-28 18:00", True), ("2026-12-28 19:00", False)], [1], id="18:00-is-night"),
        pytest.param([("2026-12-28 17:59", True), ("2026-12-28 19:00", True)], [], id="17:59-is-not-night"),
    ],
)
def test_night_doubleheader(tracked, games, expected):
    rows = [(n, start, f"G{n} @ H{n}", featured) for n, (start, featured) in enumerate(games, start=1)]

    assert tracked(rows) == expected


def test_0405_game_leaving_the_upcoming_lobby_does_not_free_the_0425_game(tracked):
    upcoming = [row for row in LOBBY_2026_12_25 if row[0] >= 158551]

    assert tracked(upcoming) == [158551, 158552, 158553]  # what the upcoming lobby alone would say
    assert tracked(upcoming, started=[LOBBY_2026_12_25[11]]) == [158552, 158553]


@pytest.mark.parametrize(
    ("late_featured", "stored", "expected"),
    [
        pytest.param(True, {1}, [], id="early-game-was-tracked"),
        pytest.param(True, {2}, [2], id="late-game-was-tracked"),
        pytest.param(True, {1, 2}, [2], id="both-stored-keeps-late"),
        pytest.param(True, set(), [2], id="neither-stored-keeps-late"),
        pytest.param(False, {1}, [], id="late-not-featured"),
    ],
)
def test_night_game_after_the_one_it_overlaps_has_started(tracked, late_featured, stored, expected):
    """The live lobby has no Featured tag, so the stored draft groups say which game was tracked."""
    assert (
        tracked([(2, LATE, "CC @ DD", late_featured)], started=[(1, EARLY, "AA @ BB", None)], stored=stored) == expected
    )


def test_featured_night_game_stays_tracked_when_the_unfeatured_one_it_overlaps_starts(tracked):
    """Nothing is stored yet: the later game has had no qualifying contest."""
    early = (1, "2026-12-28 19:15", "AA @ BB", False)
    late = (2, "2026-12-28 20:15", "CC @ DD", True)

    assert tracked([early, late]) == [2]
    assert tracked([late], started=[early]) == [2]


def test_a_game_in_both_lobbies_keeps_its_featured_tag(tracked):
    early = (1, EARLY, "AA @ BB", False)

    assert tracked([early, (2, LATE, "CC @ DD", True)], started=[early]) == [2]


def test_only_games_passing_the_game_type_and_suffix_count_towards_overlap(showdown_group):
    start = "2026-12-27 13:00"
    groups = [
        showdown_group(1, start),
        showdown_group(2, start, game_type=192),
        showdown_group(3, start, suffix="(Q1/Q2)"),
    ]

    assert select_draft_groups(groups, NFLShowdownSport).eligible == [1]


def test_a_started_game_failing_the_suffix_does_not_count_towards_overlap(tracked):
    upcoming = [(1, "2026-12-27 16:25", "SF @ KC", True)]

    assert tracked(upcoming, started=[(2, "2026-12-27 16:05", "Q1/Q2", None)]) == [1]


def test_super_bowl_suffix_is_tracked(showdown_group):
    group = showdown_group(21, "2027-02-07 18:30", suffix="(Super Bowl LXI)")

    assert select_draft_groups([group], NFLShowdownSport).eligible == [21]


def test_live_contests_of_other_game_types_are_not_games(showdown_contest):
    assert started_games([showdown_contest(1, 5, "2026-12-25 13:00", 100, game_type=1)], 96) == []


def test_started_game_has_an_eastern_start_and_its_label(showdown_contest):
    (game,) = started_games([showdown_contest(1, 158539, "2026-12-25 13:00", 91, game="GB @ CHI")], 96)

    assert str(game) == "(GB @ CHI) dg 158539 at 2026-12-25 13:00"


def test_started_game_label_is_the_last_parenthesised_part_of_the_contest_name(showdown_contest):
    contest = showdown_contest(1, 158540, "2026-12-25 16:30", 3)
    contest["n"] = "NFL Showdown $10 3-Player (Winner Takes All) (BUF @ DEN) x2"

    (game,) = started_games([contest], 96)

    assert game.label == "(BUF @ DEN)"


def _overlap_reasons(caplog):
    return [message.partition("reason: ")[2] for message in caplog.messages if "reason: " in message]


def test_skip_log_names_the_overlapped_games(tracked, caplog):
    with caplog.at_level(logging.DEBUG):
        tracked([LOBBY_2026_12_25[12]], started=[LOBBY_2026_12_25[11]])

    assert _overlap_reasons(caplog) == ["overlaps (TEN @ LV) dg 158550 at 2026-12-27 16:05"]


def test_skip_log_says_why_a_night_game_lost(tracked, caplog):
    rows = [(1, EARLY, "AA @ BB", True), (2, LATE, "CC @ DD", True), (3, LATE, "EE @ FF", False)]

    with caplog.at_level(logging.DEBUG):
        tracked(rows)
        tracked([rows[1]], started=[rows[0]], stored={1})

    early = "overlaps (AA @ BB) dg 1 at 2026-12-28 19:15"
    assert _overlap_reasons(caplog) == [
        f"{early}; Featured and not later",
        f"{early}, (CC @ DD) dg 2 at 2026-12-28 21:15; not Featured",
        f"{early}; started and already tracked",
    ]
