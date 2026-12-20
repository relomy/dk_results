"""Boundary-adapter tests for the DraftKings draftables payload (ADR-0003).

The payloads are trimmed copies of real ones (see ``draftables_payloads``).
"""

import datetime

import pytest
from pydantic import ValidationError

from dk_results.domain.draftables import Draftables, Game
from tests.domain.draftables_payloads import cfb_payload, golf_payload


def test_live_competition_gives_home_player_vs_away_and_away_player_at_home() -> None:
    matchups = Draftables.from_payload(cfb_payload()).matchups_by_draftable_id()

    # UF @ MIZZ, Live: MIZZ is home, UF is away.
    assert matchups["44324599"] == "vs. UF"
    assert matchups["44324584"] == "at MIZZ"


def test_final_competition_still_gives_the_opponent() -> None:
    matchups = Draftables.from_payload(cfb_payload()).matchups_by_draftable_id()

    # BAMA @ MSST, ScoresOfficial: MSST is home, BAMA is away.
    assert matchups["44324334"] == "vs. BAMA"
    assert matchups["44324318"] == "at MSST"


def test_golf_tournament_has_no_matchup() -> None:
    matchups = Draftables.from_payload(golf_payload()).matchups_by_draftable_id()

    assert matchups == {"44384982": None, "44384983": None}


def test_player_on_neither_team_has_no_matchup() -> None:
    payload = cfb_payload()
    payload["draftables"][0]["teamAbbreviation"] = "UGA"

    matchups = Draftables.from_payload(payload).matchups_by_draftable_id()

    assert matchups["44324599"] is None


def test_draftable_whose_competition_is_not_listed_has_no_matchup() -> None:
    payload = cfb_payload()
    payload["draftables"][0]["competition"]["competitionId"] = 1

    matchups = Draftables.from_payload(payload).matchups_by_draftable_id()

    assert matchups["44324599"] is None


@pytest.mark.parametrize(
    ("path", "field"),
    [
        (("draftables", 0, "draftableId"), "draftableId"),
        (("draftables", 0, "teamAbbreviation"), "teamAbbreviation"),
        (("draftables", 0, "competition", "competitionId"), "competitionId"),
        (("competitions",), "competitions"),
    ],
)
def test_missing_required_field_raises_naming_field(path, field) -> None:
    payload = cfb_payload()
    parent = payload
    for key in path[:-1]:
        parent = parent[key]
    del parent[path[-1]]

    with pytest.raises(ValidationError) as excinfo:
        Draftables.from_payload(payload)

    message = str(excinfo.value)
    assert field in message
    assert "Field required" in message


def test_draftables_is_frozen() -> None:
    draftables = Draftables.from_payload(golf_payload())

    with pytest.raises(ValidationError):
        draftables.draftables = []


def _game(competition_id, state, home="MIZZ", away="UF", start="2026-10-03T19:30:00.0000000Z") -> dict:
    competition = {
        "competitionId": competition_id,
        "homeTeam": {"abbreviation": home},
        "awayTeam": {"abbreviation": away},
        "competitionState": state,
    }
    if start is not None:
        competition["startTime"] = start
    return competition


def test_games_map_each_competition_state_and_sort_by_start_time_then_id() -> None:
    payload = {
        "draftables": [],
        "competitions": [
            _game(9, "ScoresOfficial", start="2026-10-03T19:30:00.0000000Z"),
            _game(3, "Live", start="2026-10-03T16:00:00.0000000Z"),
            _game(2, "Upcoming", start="2026-10-03T19:30:00.0000000Z"),
            _game(5, "Postponed", start="2026-10-04T01:00:00.0000000Z"),
        ],
    }

    games = Draftables.from_payload(payload).games()

    assert [(g.competition_id, g.state) for g in games] == [
        (3, "live"),
        (2, "upcoming"),
        (9, "final"),
        (5, "unknown"),
    ]
    assert games[0] == Game(
        competition_id=3,
        away="UF",
        home="MIZZ",
        state="live",
        start_time=datetime.datetime(2026, 10, 3, 16, 0, tzinfo=datetime.UTC),
    )


def test_games_skip_competition_missing_start_time_or_unparseable_and_keep_the_rest() -> None:
    payload = {
        "draftables": [],
        "competitions": [_game(1, "Live", start=None), _game(2, "Live", start="soon"), _game(3, "Live")],
    }

    assert [g.competition_id for g in Draftables.from_payload(payload).games()] == [3]


def test_games_skip_competition_with_no_opponent() -> None:
    payload = {"draftables": [], "competitions": [_game(1, "Upcoming", home="Golf", away="Golf")]}

    assert Draftables.from_payload(payload).games() == []


@pytest.mark.parametrize(
    "broken",
    [
        {"homeTeam": None},
        {"awayTeam": None},
        {"homeTeam": {}},
        {"awayTeam": {}},
        {"competitionId": None},
    ],
)
def test_games_skip_competition_missing_an_id_or_team_and_keep_the_rest(broken) -> None:
    incomplete = {k: v for k, v in _game(1, "Live").items() if k not in broken}
    incomplete.update({k: v for k, v in broken.items() if v is not None})
    payload = {"draftables": [], "competitions": [incomplete, _game(2, "Live")]}

    draftables = Draftables.from_payload(payload)

    assert [g.competition_id for g in draftables.games()] == [2]


def test_competition_missing_a_team_does_not_cost_the_other_matchups() -> None:
    payload = cfb_payload()
    del payload["competitions"][0]["homeTeam"]
    broken_id = payload["competitions"][0]["competitionId"]

    matchups = Draftables.from_payload(payload).matchups_by_draftable_id()
    broken_ids = {
        str(d["draftableId"]) for d in payload["draftables"] if d["competition"]["competitionId"] == broken_id
    }

    assert all(matchups[i] is None for i in broken_ids)
    assert any(matchup is not None for i, matchup in matchups.items() if i not in broken_ids)


@pytest.mark.parametrize("state", [None, "Postponed"])
def test_games_missing_or_null_state_is_unknown_and_kept(state) -> None:
    competition = _game(1, "Live")
    if state is None:
        del competition["competitionState"]
    else:
        competition["competitionState"] = state
    payload = {"draftables": [], "competitions": [competition, _game(2, "Live")]}

    games = Draftables.from_payload(payload).games()

    assert [(g.competition_id, g.state) for g in games] == [(1, "unknown"), (2, "live")]


@pytest.mark.parametrize("side", ["home", "away"])
def test_games_skip_competition_with_an_empty_team_abbreviation(side) -> None:
    payload = {"draftables": [], "competitions": [_game(1, "Live", **{side: ""}), _game(2, "Live")]}

    assert [g.competition_id for g in Draftables.from_payload(payload).games()] == [2]


@pytest.mark.parametrize(
    "broken",
    [
        {"competitionId": "x"},
        {"homeTeam": "MIZZ"},
        {"awayTeam": {"abbreviation": 5}},
        {"startTime": 12345},
        {"competitionState": 5},
    ],
)
def test_wrong_typed_competition_field_does_not_cost_the_other_games_or_matchups(broken) -> None:
    payload = cfb_payload()
    payload["competitions"][0].update(broken)
    other = payload["competitions"][1]["competitionId"]

    draftables = Draftables.from_payload(payload)

    assert other in [g.competition_id for g in draftables.games()]
    assert any(matchup is not None for matchup in draftables.matchups_by_draftable_id().values())


def test_games_keep_the_first_competition_for_a_repeated_id() -> None:
    payload = {
        "draftables": [],
        "competitions": [_game(1, "Live", home="MIZZ", away="UF"), _game(1, "Upcoming", home="MSST", away="BAMA")],
    }

    games = Draftables.from_payload(payload).games()

    assert [(g.competition_id, g.home, g.away) for g in games] == [(1, "MIZZ", "UF")]


def test_games_log_one_warning_for_competitions_with_an_unusable_start_time(caplog) -> None:
    payload = {
        "draftables": [],
        "competitions": [
            _game(1, "Live", start="2026-10-03 19:30"),
            _game(2, "Live", start="soon"),
            _game(3, "Live", start=None),
            _game(4, "Live"),
        ],
    }

    with caplog.at_level("WARNING", logger="dk_results.domain.draftables"):
        games = Draftables.from_payload(payload).games()

    assert [g.competition_id for g in games] == [4]
    assert caplog.messages == ["skipped 2 competitions with an unparseable or zone-less startTime"]
