"""Tests for ``build_slate``: one ``Candidate`` per person and eligible slot of the sport."""

import pytest

from dk_results.analytics.lineup_solver import Candidate
from dk_results.analytics.slate import build_slate
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import NFLShowdownSport, NFLSport


def _row(name: str, roster_pos: str, salary: int, fpts: float = 0.0) -> Player:
    player = Player(name, "", roster_pos, salary, "Final", "TM")
    player.fpts = fpts
    return player


def _showdown(*people: tuple[str, int, int, float]) -> tuple[dict[str, Player], SlotListings]:
    """(name, CPT salary, FLEX salary, base points): the pool holds the FLEX row."""
    players: dict[str, Player] = {}
    listings = SlotListings()
    for name, cpt_salary, flex_salary, fpts in people:
        listings.add(_row(name, "CPT", cpt_salary))
        flex = _row(name, "FLEX", flex_salary, fpts)
        listings.add(flex)
        players[name] = flex
    return players, listings


def test_showdown_slate_has_a_candidate_per_slot_listing_at_its_own_price_and_points() -> None:
    players, listings = _showdown(("Ace", 12600, 8400, 25.5), ("Bee", 10800, 7200, 20.0))

    slate = build_slate(NFLShowdownSport, players, listings)

    assert slate == [
        Candidate("Ace", "CPT", 12600, 38.25),
        Candidate("Ace", "FLEX", 8400, 25.5),
        Candidate("Bee", "CPT", 10800, 30.0),
        Candidate("Bee", "FLEX", 7200, 20.0),
    ]


def test_captain_points_round_half_to_even_to_cents() -> None:
    players, listings = _showdown(("Half", 9000, 6000, 20.43))

    slate = build_slate(NFLShowdownSport, players, listings)

    # 20.43 x 1.5 = 30.645 exactly, which rounds half-to-even to 30.64 (not 30.65).
    assert [c.points for c in slate] == [30.64, 20.43]


def test_classic_slate_has_a_candidate_per_eligible_slot_of_the_sport() -> None:
    players = {
        "Rex": _row("Rex", "RB/FLEX", 6000, 14.5),
        "Quinn": _row("Quinn", "QB", 7000, 20.0),
        "Kicker": _row("Kicker", "K", 4000, 5.0),
    }

    slate = build_slate(NFLSport, players, SlotListings.from_players(players.values()))

    # Eligibility tokens are split ("RB/FLEX"); "K" is not an NFL slot, so it is dropped.
    assert slate == [
        Candidate("Rex", "RB", 6000, 14.5),
        Candidate("Rex", "FLEX", 6000, 14.5),
        Candidate("Quinn", "QB", 7000, 20.0),
    ]


def test_classic_points_are_the_pool_points_unrounded() -> None:
    players = {"Rex": _row("Rex", "RB", 6000, 14.555)}

    slate = build_slate(NFLSport, players, SlotListings.from_players(players.values()))

    assert [c.points for c in slate] == [14.555]


def test_a_slot_with_no_listing_is_a_data_bug() -> None:
    class _Broken(SlotListings):
        def listing(self, name, slot):
            return None

    players = {"Rex": _row("Rex", "RB", 6000, 14.5)}
    listings = _Broken.from_players(players.values())

    with pytest.raises(ValueError, match="No salary listing for 'Rex' in slot 'RB'"):
        build_slate(NFLSport, players, listings)
