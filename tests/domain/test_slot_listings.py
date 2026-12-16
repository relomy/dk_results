from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListing, SlotListings

CAPTAIN = SlotListing("Player A", "CPT", "100", 9000)
UTIL = SlotListing("Player A", "UTIL", "200", 6000)


def _listed(name: str, roster_position: str, draftable_id: str, salary: int) -> Player:
    return Player(name, "QB", roster_position, salary, "Final", "BUF", draftable_id=draftable_id)


def test_showdown_captain_slot_gets_the_captain_listing(showdown_slot_listings):
    listing = showdown_slot_listings.listing("Player A", "CPT")

    assert listing == CAPTAIN
    assert CAPTAIN.is_captain


def test_showdown_other_slots_get_the_util_flex_listing(showdown_slot_listings):
    assert showdown_slot_listings.listing("Player A", "UTIL") == UTIL
    assert showdown_slot_listings.listing("Player A", "FLEX") == UTIL
    assert not UTIL.is_captain


def test_showdown_owner_names_the_listing_of_a_draftable_id(showdown_slot_listings):
    assert showdown_slot_listings.owner("100") == CAPTAIN
    assert showdown_slot_listings.owner("200") == UTIL


def test_classic_any_slot_gives_the_only_listing():
    listings = SlotListings.from_players([_listed("Tom Brady", "QB", "9", 7000)])
    only = SlotListing("Tom Brady", "QB", "9", 7000)

    assert listings.listing("Tom Brady", "QB") == only
    assert listings.listing("Tom Brady", "FLEX") == only
    assert listings.owner("9") == only


def test_unknown_name_or_id_is_none(showdown_slot_listings):
    assert showdown_slot_listings.listing("Nobody", "CPT") is None
    assert showdown_slot_listings.owner("404") is None


def test_captain_only_listing_serves_any_slot():
    listings = SlotListings.from_players([_listed("Solo", "CPT", "5", 300)])

    assert listings.listing("Solo", "FLEX") == SlotListing("Solo", "CPT", "5", 300)


def test_captain_slot_without_a_captain_listing_falls_back_to_the_util_flex_listing():
    listings = SlotListings.from_players([_listed("Josh Allen", "FLEX", "2", 11400)])

    assert listings.listing("Josh Allen", "CPT") == SlotListing("Josh Allen", "FLEX", "2", 11400)


def test_slots_are_the_roster_position_tokens_in_file_order():
    listings = SlotListings.from_players([_listed("Rex", "RB/FLEX", "1", 6000)])

    assert listings.slots("Rex") == ("RB", "FLEX")


def test_showdown_slots_merge_both_listings_without_repeats(showdown_slot_listings):
    assert showdown_slot_listings.slots("Player A") == ("CPT", "UTIL")


def test_unknown_name_has_no_slots(showdown_slot_listings):
    assert showdown_slot_listings.slots("Nobody") == ()
