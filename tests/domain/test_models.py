import datetime

import pytest
from pydantic import ValidationError

from dk_results.domain.contest import Contest
from dk_results.domain.lineup import Lineup
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import NFLSport
from dk_results.domain.user import User


def test_player_post_init_splits_roster_pos_and_casts_salary():
    player = Player("A", "QB", "QB/FLEX", 5500, "NE@NYJ 1:00PM ET", "NE")

    assert player.roster_pos == ["QB", "FLEX"]
    assert player.salary == 5500


def test_player_update_stats_sets_value_and_matchup_info():
    player = Player("A", "QB", "QB", 5000, "NE@NYJ 1:00PM ET", "NE")

    player.update_stats("QB", "12.5%", "25.0")

    assert player.standings_pos == "QB"
    assert player.ownership == 0.125
    assert player.fpts == 25.0
    assert player.value == 5.0
    assert player.matchup_info == "vs. NYJ"


def test_player_update_stats_handles_zero_points():
    player = Player("A", "QB", "QB", 5000, "NE@NYJ 1:00PM ET", "NE")

    player.update_stats("QB", "0%", "0")

    assert player.value == 0


def test_player_get_matchup_info_non_matchup_and_status():
    player = Player("A", "QB", "QB", 5000, "Final", "NE")

    assert player.get_matchup_info() == "Final"

    player.game_info = "GOLF"
    assert player.get_matchup_info() == "GOLF"


def test_player_get_matchup_info_home_team():
    player = Player("A", "QB", "QB", 5000, "NYJ@NE 1:00PM ET", "NE")

    assert player.get_matchup_info() == "at NYJ"


def test_player_writeable_formats_rows():
    player = Player("A", "QB", "QB", 5000, "NE@NYJ 1:00PM ET", "NE")
    player.update_stats("QB", "10%", "20")

    assert player.writeable("NFL") == [
        "QB",
        "A",
        "NE",
        "vs. NYJ",
        5000,
        0.1,
        20.0,
        4.0,
    ]
    assert player.writeable("PGA") == ["QB", "A", 5000, 0.1, 20.0]


def test_player_str_and_repr_smoke():
    player = Player("A", "QB", "QB", 5000, "NE@NYJ 1:00PM ET", "NE")

    assert "Player" in str(player)
    assert "Player(" in repr(player)


def test_user_set_lineup_keeps_salary_and_sets_lineup():
    player = Player("A", "QB", "QB", 5000, "NE@NYJ 1:00PM ET", "NE")
    user = User(1, "1", "User", "0", 100.0, "QB A")

    user.set_lineup([player])

    assert user.salary == 50000
    assert user.lineup == [player]


def test_user_set_lineup_obj_updates_salary_and_lineupobj():
    players = {"A": Player("A", "QB", "QB", 5000, "NE@NYJ 1:00PM ET", "NE")}
    lineup = Lineup(NFLSport, players, "QB A", SlotListings.from_players(players.values()))
    user = User(1, "1", "User", "0", 100.0, "QB A")

    user.set_lineup_obj(lineup)

    assert user.salary == 45000
    assert user.lineupobj is lineup


def test_user_str_and_repr_smoke():
    user = User(1, "1", "User", "0", 100.0, "QB A")

    assert "User" in str(user)
    assert "User(" in repr(user)


def test_contest_fields_and_flags_from_dict():
    contest = Contest.from_lobby(
        {
            "sd": "/Date(1700000000000)/",
            "n": " Contest ",
            "id": 123,
            "dg": 10,
            "po": 1000,
            "m": 100,
            "a": 25,
            "ec": 1,
            "mec": 1,
            "attr": {"IsDoubleUp": True, "IsGuaranteed": True, "IsStarred": True},
            "gameType": "Classic",
            "gameTypeId": 1,
        },
        "NFL",
    )

    assert contest.name == "Contest"
    assert contest.id == 123
    assert contest.is_double_up is True
    assert contest.is_guaranteed is True
    assert contest.is_starred is True
    assert isinstance(contest.start_dt, datetime.datetime)


def test_contest_get_dt_from_timestamp_and_str_smoke():
    contest = Contest.from_lobby(
        {
            "sd": "/Date(0)/",
            "n": "Contest",
            "id": 123,
            "dg": 10,
            "po": 1000,
            "m": 100,
            "a": 25,
            "ec": 1,
            "mec": 1,
            "attr": {},
            "gameType": "Classic",
            "gameTypeId": 1,
        },
        "NFL",
    )

    assert contest.get_dt_from_timestamp("/Date(0)/") == datetime.datetime.fromtimestamp(0)
    assert "Contest" in str(contest)


def _lobby_row(**overrides):
    row = {
        "sd": "/Date(1700000000000)/",
        "n": "Contest",
        "id": 123,
        "dg": 10,
        "po": 1000,
        "m": 100,
        "a": 25,
        "ec": 1,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True, "IsStarred": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }
    row.update(overrides)
    return row


def _error_locations(error: ValidationError) -> set[str]:
    """The fields a ValidationError names (exact, not a substring match).

    A flag is ``attr.<flag>``; a union field such as ``po: int | float`` reports one
    error per branch (``po.int``, ``po.float``), so the union branch is dropped from the path.
    """
    return {".".join(str(part) for part in e["loc"][:2] if part not in ("int", "float")) for e in error.errors()}


@pytest.mark.parametrize(
    ("alias", "attribute"),
    [("IsDoubleUp", "is_double_up"), ("IsGuaranteed", "is_guaranteed"), ("IsStarred", "is_starred")],
)
def test_contest_null_flag_counts_as_false(alias, attribute):
    attr = {"IsDoubleUp": True, "IsGuaranteed": True, "IsStarred": True, alias: None}
    flags = Contest.from_lobby(_lobby_row(attr=attr), "NFL").attr.model_dump()
    assert flags == {"is_double_up": True, "is_guaranteed": True, "is_starred": True, attribute: False}


def test_contest_all_flags_null_count_as_false():
    attr = {"IsDoubleUp": None, "IsGuaranteed": None, "IsStarred": None}
    contest = Contest.from_lobby(_lobby_row(attr=attr), "NFL")
    assert (contest.is_double_up, contest.is_guaranteed, contest.is_starred) == (False, False, False)


@pytest.mark.parametrize("flag", ["IsDoubleUp", "IsGuaranteed", "IsStarred"])
def test_contest_invalid_flag_value_still_raises(flag):
    with pytest.raises(ValidationError) as excinfo:
        Contest.from_lobby(_lobby_row(attr={flag: "not-a-bool"}), "NFL")
    assert _error_locations(excinfo.value) == {f"attr.{flag}"}


@pytest.mark.parametrize("field", ["sd", "n", "id", "dg", "po", "m", "a", "ec", "mec", "gameType", "gameTypeId"])
@pytest.mark.parametrize("null", [True, False])
def test_contest_missing_or_null_required_field_still_raises_naming_it(field, null):
    row = _lobby_row()
    if null:
        row[field] = None
    else:
        del row[field]
    with pytest.raises(ValidationError) as excinfo:
        Contest.from_lobby(row, "NFL")
    assert _error_locations(excinfo.value) == {field}


@pytest.mark.parametrize("null", [True, False])
def test_contest_missing_or_null_attr_still_raises(null):
    row = _lobby_row()
    if null:
        row["attr"] = None
    else:
        del row["attr"]
    with pytest.raises(ValidationError) as excinfo:
        Contest.from_lobby(row, "NFL")
    assert _error_locations(excinfo.value) == {"attr"}
