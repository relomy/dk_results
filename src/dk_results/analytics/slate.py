"""Build the solver's candidate slate from the player pool and slot listings."""

from __future__ import annotations

from decimal import ROUND_HALF_EVEN, Decimal

from dk_results.analytics.lineup_solver import Candidate
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import Sport

_CENT = Decimal("0.01")


def _points(player: Player, sport: Sport | type[Sport], slot: str) -> float:
    multiplier = sport.slot_multiplier(slot)
    if multiplier == 1:
        return player.fpts  # a classic slot scores the pool's points untouched
    return float((Decimal(str(player.fpts)) * multiplier).quantize(_CENT, ROUND_HALF_EVEN))


def build_slate(
    sport: Sport | type[Sport],
    players: dict[str, Player],
    slot_listings: SlotListings,
) -> list[Candidate]:
    """One candidate per (person, slot the sport has and the person is listed for).

    Pure. ``players`` is keyed by ``Player.name``, which is how ``slot_listings``
    resolves a person. Salary comes from the slot's own listing (the Showdown
    Captain's exact CPT price). Points are the pool's base points times the slot
    multiplier, rounded half-to-even to 2 decimals as DraftKings rounds them.

    Raises:
        ValueError: a slot the person is eligible for has no listing.
    """
    sport_slots = set(sport.positions)
    candidates: list[Candidate] = []
    for key, player in players.items():
        for slot in slot_listings.slots(player.name):
            if slot not in sport_slots:
                continue
            listing = slot_listings.listing(player.name, slot)
            if listing is None:
                raise ValueError(f"No salary listing for {player.name!r} in slot {slot!r}")
            candidates.append(
                Candidate(person=key, slot=slot, salary=listing.salary, points=_points(player, sport, slot))
            )
    return candidates
