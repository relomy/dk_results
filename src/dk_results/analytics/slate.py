"""Build the solver's candidate slate from the player pool and slot listings."""

from __future__ import annotations

from dk_results.analytics.lineup_solver import Candidate
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import Sport


def build_slate(
    sport: Sport | type[Sport],
    players: dict[str, Player],
    slot_listings: SlotListings,
) -> list[Candidate]:
    """One candidate per (person, slot the sport has and the person is listed for).

    Salary comes from the slot's own listing (the Showdown Captain's exact CPT
    price); points are the pool's base points times the slot multiplier.
    """
    slots = tuple(dict.fromkeys(sport.positions))
    candidates: list[Candidate] = []
    for key, player in players.items():
        eligible = slot_listings.slots(player.name)
        for slot in slots:
            if slot not in eligible:
                continue
            listing = slot_listings.listing(player.name, slot)
            salary = listing.salary if listing else player.salary
            points = player.fpts * float(sport.slot_multiplier(slot))
            candidates.append(Candidate(person=key, slot=slot, salary=salary, points=points))
    return candidates
