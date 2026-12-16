import pytest

from dk_results.domain.lineup import (
    Lineup,
    LineupParseError,
    LockedSlot,
    SlotPlayer,
    normalize_name,
    parse_lineup_string,
)
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import Sport


class DummySport(Sport):
    positions = ("RB", "WR", "FLEX")


class ShowdownSport(Sport):
    positions = ("CPT", "UTIL")


def _parse(players: dict[str, Player], lineup_str: str) -> list:
    return parse_lineup_string(DummySport, players, lineup_str, SlotListings.from_players(players.values()))


def test_parse_lineup_string_handles_position_swap():
    players = {"John Doe": Player("John Doe", "RB", "RB", 5000, "AAA@BBB 7:00PM", "AAA")}

    lineup = _parse(players, "FLEX John Doe")

    assert lineup[0].pos == "FLEX"
    assert players["John Doe"].pos == "RB"


def test_lineup_str_formats_players():
    players = {"John Doe": Player("John Doe", "RB", "RB", 5000, "AAA@BBB 7:00PM", "AAA")}

    lineup = Lineup(DummySport, players, "RB John Doe", SlotListings.from_players(players.values()))
    assert str(lineup) == "RB John Doe "


def test_parse_lineup_string_preserves_locked_slot():
    lineup = _parse({}, "RB LOCKED")

    assert lineup == [LockedSlot("RB")]
    assert lineup[0].name == "LOCKED 🔒"
    assert lineup[0].salary == 0


def test_parse_lineup_string_rejects_unknown_player_with_position_and_name():
    with pytest.raises(LineupParseError, match=r"WR.*Unknown Player"):
        _parse({}, "WR Unknown Player")


def test_parse_lineup_string_does_not_return_partial_lineup_for_unknown_player():
    with pytest.raises(LineupParseError, match="Unknown Player"):
        _parse({"John Doe": Player("John Doe", "RB", "RB", 5000, "", "")}, "RB John Doe WR Unknown Player")


def test_parse_lineup_string_strips_trailing_space_on_last_slot():
    # DraftKings' standings CSV always ends the Lineup field with a trailing
    # space, which lands on the last slot's player name after tokenizing.
    players = {"Lions": Player("Lions", "DST", "DST", 3400, "Final", "DET")}

    lineup = _parse(players, "FLEX Lions ")

    assert lineup[0].pos == "FLEX"
    assert lineup[0].name == "Lions"


def test_parse_lineup_string_rejects_a_pool_player_without_a_salary_listing():
    players = {"John Doe": Player("John Doe", "RB", "RB", 5000, "", "")}

    with pytest.raises(LineupParseError, match=r"RB.*John Doe"):
        parse_lineup_string(DummySport, players, "RB John Doe", SlotListings())


def test_captain_slot_without_a_captain_listing_takes_the_util_listing():
    util = Player("Player A", "F", "UTIL", 6000, "SAS@BOS", "SAS", draftable_id="200")

    (captain,) = parse_lineup_string(
        ShowdownSport, {"Player A": util}, "CPT Player A", SlotListings.from_players([util])
    )

    assert isinstance(captain, SlotPlayer)
    assert (captain.pos, captain.salary, captain.draftable_id) == ("CPT", 6000, "200")


def test_normalize_name_strips_surrounding_whitespace():
    assert normalize_name(" Lions ") == "Lions"
