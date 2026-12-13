from dk_results.domain.slot_listings import SlotListings


def _showdown() -> SlotListings:
    listings = SlotListings()
    listings.add("Josh Allen", "CPT", "1", 17100)
    listings.add("Josh Allen", "FLEX", "2", 11400)
    return listings


def test_showdown_captain_slot_gets_the_captain_listing():
    assert _showdown().entry("Josh Allen", "CPT") == ("1", 17100)


def test_showdown_other_slots_get_the_util_flex_listing():
    listings = _showdown()
    assert listings.entry("Josh Allen", "FLEX") == ("2", 11400)
    assert listings.entry("Josh Allen", "UTIL") == ("2", 11400)


def test_showdown_owner_names_the_player_and_slot():
    listings = _showdown()
    assert listings.owner("1") == ("Josh Allen", "CPT")
    assert listings.owner("2") == ("Josh Allen", "FLEX")


def test_classic_any_slot_gives_the_only_listing():
    listings = SlotListings()
    listings.add("Tom Brady", "QB", "9", 7000)
    assert listings.entry("Tom Brady", "QB") == ("9", 7000)
    assert listings.entry("Tom Brady", "FLEX") == ("9", 7000)
    assert listings.owner("9") == ("Tom Brady", "QB")


def test_unknown_name_or_id_is_none():
    listings = _showdown()
    assert listings.entry("Nobody", "CPT") is None
    assert listings.owner("404") is None


def test_captain_only_listing_serves_any_slot():
    listings = SlotListings()
    listings.add("Solo", "CPT", "5", 300)
    assert listings.entry("Solo", "FLEX") == ("5", 300)
