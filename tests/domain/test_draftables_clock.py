"""Game state and minutes remaining, on Competitions trimmed from payloads captured on 2026-12-27.

The overtime cases are synthetic: no overtime has been observed.
"""

from typing import Any

import pytest

from dk_results.domain import draftables
from dk_results.domain.draftables import Draftables, Game


def _competition(
    sport: str, state: str, period: str | None = None, minutes: str | None = None, seconds: str | None = None
) -> dict[str, Any]:
    attributes = [{"typeId": 23, "value": "2"}]
    attributes += [
        {"typeId": type_id, "value": value}
        for type_id, value in ((8, period), (10, minutes), (11, seconds))
        if value is not None
    ]
    return {
        "competitionId": 6213485,
        "sport": sport,
        "homeTeam": {"abbreviation": "DEN"},
        "awayTeam": {"abbreviation": "IND"},
        "competitionState": state,
        "startTime": "2026-12-28T01:00:00.0000000Z",
        "competitionAttributes": attributes,
    }


def _game(competition: dict[str, Any]) -> Game:
    (game,) = Draftables.from_payload({"draftables": [], "competitions": [competition]}).games()
    return game


@pytest.mark.parametrize(
    ("competition", "expected"),
    [
        pytest.param(_competition("NBA", "Live", "4", "8", "48"), 8.8, id="nba live"),
        pytest.param(_competition("NBA", "Live", "2", "4", "18"), 28.3, id="nba second quarter"),
        pytest.param(_competition("NBA", "Live", "2", "0", "0"), 24.0, id="nba halftime"),
        pytest.param(_competition("NBA", "Live", "3", "0", "0"), 12.0, id="nba end of period"),
        pytest.param(_competition("NBA", "Live", "4", "10", "4"), 10.07, id="unpadded seconds"),
        pytest.param(_competition("NFL", "Live", "2", "0", "0"), 30.0, id="nfl halftime"),
        pytest.param(_competition("NFL", "Live", "3", "12", "16"), 27.27, id="nfl live"),
        pytest.param(_competition("NBA", "Live", "5", "3", "30"), 3.5, id="synthetic nba overtime"),
        pytest.param(_competition("NFL", "Live", "5", "12", "0"), 12.0, id="synthetic nfl overtime"),
    ],
)
def test_live_game_gives_minutes_remaining(competition, expected) -> None:
    game = _game(competition)

    assert (game.state, game.time_remaining_minutes) == ("live", expected)


@pytest.mark.parametrize(
    "competition",
    [
        pytest.param(_competition("NBA", "Live", None, "8", "48"), id="no period"),
        pytest.param(_competition("NBA", "Live", "4", None, "48"), id="no minutes"),
        pytest.param(_competition("NBA", "Live", "4", "8", None), id="no seconds"),
        pytest.param(_competition("NBA", "Live", "0", "8", "48"), id="period below one"),
        pytest.param(_competition("NBA", "Live", "4", "12", "1"), id="clock longer than the period"),
        pytest.param(_competition("NBA", "Live", "5", "5", "1"), id="clock longer than nba overtime"),
        pytest.param(_competition("NFL", "Live", "1", "15", "1"), id="clock longer than the quarter"),
        pytest.param(_competition("NBA", "Live", "4", "8", "60"), id="seconds out of range"),
        pytest.param(_competition("NBA", "Live", "4", "-1", "0"), id="negative minutes"),
        pytest.param(_competition("NBA", "Live", "4", "Final", "0"), id="text minutes"),
        pytest.param(_competition("CFB", "Live", "3", "12", "16"), id="sport with no known format"),
        pytest.param({**_competition("NBA", "Live"), "competitionAttributes": None}, id="null attributes"),
        pytest.param({**_competition("NBA", "Live"), "competitionAttributes": [{"typeId": 8}]}, id="bad attribute"),
    ],
)
def test_untrustworthy_clock_is_omitted_and_the_game_kept(competition) -> None:
    game = _game(competition)

    assert (game.state, game.time_remaining_minutes) == ("live", None)


@pytest.mark.parametrize(
    ("competition", "state"),
    [
        pytest.param(_competition("NBA", "CompetitionOver", "4"), "final", id="finished, unofficial"),
        pytest.param(_competition("NBA", "ScoresOfficial", "4"), "final", id="official"),
        pytest.param(_competition("NBA", "Upcoming"), "upcoming", id="upcoming"),
        pytest.param(_competition("NBA", "CompetitionOver", "4", "0", "0"), "final", id="stale clock"),
    ],
)
def test_game_that_is_not_live_has_no_minutes_remaining(competition, state) -> None:
    game = _game(competition)

    assert (game.state, game.time_remaining_minutes) == (state, None)


def test_each_unrecognised_state_is_logged_once(caplog) -> None:
    draftables._warn_unrecognised_state.cache_clear()

    with caplog.at_level("WARNING", logger="dk_results.domain.draftables"):
        for state in ("Postponed", "Postponed", "Cancelled", "Postponed"):
            assert _game(_competition("NBA", state)).state == "unknown"

    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ("WARNING", "unrecognised competitionState='Postponed'; publishing the game as unknown"),
        ("WARNING", "unrecognised competitionState='Cancelled'; publishing the game as unknown"),
    ]
