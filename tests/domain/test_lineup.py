import copy
import pickle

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


def _slot() -> SlotPlayer:
    pool = Player("John Doe", "RB", "RB/FLEX", 5000, "AAA@BBB 7:00PM", "AAA", draftable_id="1")
    (slot,) = parse_lineup_string(DummySport, {"John Doe": pool}, "FLEX John Doe", SlotListings.from_players([pool]))
    assert isinstance(slot, SlotPlayer)
    return slot


def test_a_slot_exposes_none_of_the_pool_players_methods():
    slot = _slot()
    pool_methods = [name for name in dir(Player) if not name.startswith("_") and callable(getattr(Player, name))]

    for name in pool_methods:
        assert not hasattr(slot, name), name


def test_a_slot_cannot_be_assigned_to():
    with pytest.raises(AttributeError):
        _slot().ownership = 0.5  # ty: ignore[invalid-assignment]


def test_a_slot_that_matches_its_pool_player_is_still_a_slot_player():
    pool = Player("John Doe", "RB", "RB", 5000, "AAA@BBB 7:00PM", "AAA", draftable_id="1")

    (slot,) = _parse({"John Doe": pool}, "RB John Doe")

    assert isinstance(slot, SlotPlayer)


def test_a_slot_reads_the_pool_players_stats_with_its_own_label_and_salary():
    pool = Player("John Doe", "RB", "RB/FLEX", 5000, "AAA@BBB 7:00PM", "AAA", draftable_id="1")
    (slot,) = _parse({"John Doe": pool}, "FLEX John Doe")
    pool.update_stats("RB/FLEX", "25%", "20")

    assert (slot.name, slot.team_abbv, slot.game_info, slot.matchup_info) == (
        "John Doe",
        "AAA",
        "AAA@BBB 7:00PM",
        "vs. BBB",
    )
    assert (slot.ownership, slot.fpts, slot.value) == (0.25, 20.0, 4.0)
    assert (slot.pos, slot.salary, slot.draftable_id) == ("FLEX", 5000, "1")


def test_slot_str_uses_the_player_format_with_the_slots_pos_and_salary():
    pool = Player("John Doe", "RB", "RB/FLEX", 5000, "AAA@BBB 7:00PM", "AAA", draftable_id="1")
    pool.update_stats("RB/FLEX", "25%", "20")
    (slot,) = parse_lineup_string(DummySport, {"John Doe": pool}, "FLEX John Doe", SlotListings.from_players([pool]))

    assert str(slot) == "[Player] FLEX John Doe Sal: $5000 - 0.2500 - 20.0 pts Game_Info: AAA@BBB 7:00PM Team_Abbv: AAA"


def test_a_slot_survives_copying_with_its_own_fields_and_the_pools_stats():
    slot = _slot()
    slot._player.update_stats("RB/FLEX", "25%", "20")

    for clone in (copy.deepcopy(slot), pickle.loads(pickle.dumps(slot))):
        assert (clone.pos, clone.salary, clone.draftable_id, clone.name) == ("FLEX", 5000, "1", "John Doe")
        assert (clone.ownership, clone.fpts, clone.value) == (0.25, 20.0, 4.0)
