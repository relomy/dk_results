"""Which salary-file listing a roster slot draws on.

DraftKings lists every Showdown player twice, once priced for the Captain slot
(``CPT``) and once for the UTIL/FLEX slots, each with its own draftable ID. The
person-level pool keeps one row per name; ``SlotListings`` keeps both listings so
a slot can be resolved to the right salary and draftable ID.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from .player import Player

CAPTAIN_SLOT = "CPT"


@dataclass(frozen=True)
class SlotListing:
    """One salary-file row: a player priced for a roster slot (``CPT`` or the row's roster position)."""

    name: str
    slot: str
    draftable_id: str | None
    salary: int

    @property
    def is_captain(self) -> bool:
        return self.slot == CAPTAIN_SLOT


class SlotListings:
    """Salary-file listings by player name and slot, built from the "Roster Position" column."""

    def __init__(self) -> None:
        self._captain: dict[str, SlotListing] = {}
        self._util_flex: dict[str, SlotListing] = {}
        self._owners: dict[str, SlotListing] = {}
        self._slots: dict[str, list[str]] = {}
        self._ids: dict[str, set[str]] = {}

    @classmethod
    def from_players(cls, players: Iterable[Player]) -> "SlotListings":
        """The listings of these salary-file players, one per player (a classic sport's whole pool)."""
        listings = cls()
        for player in players:
            listings.add(player)
        return listings

    def add(self, player: Player) -> None:
        """Record one salary-file row."""
        listing = SlotListing(player.name, (player.roster_pos_raw or "").strip(), player.draftable_id, player.salary)
        if listing.is_captain:
            self._captain[listing.name] = listing
        else:
            self._util_flex[listing.name] = listing
        self._remember_slots(listing)
        if listing.draftable_id:
            self._owners[listing.draftable_id] = listing
            self._ids.setdefault(listing.name, set()).add(listing.draftable_id)

    def _remember_slots(self, listing: SlotListing) -> None:
        known = self._slots.setdefault(listing.name, [])
        known.extend(t for t in dict.fromkeys(listing.slot.split("/")) if t and t not in known)

    def listing(self, name: str, slot: str) -> SlotListing | None:
        """The listing ``name`` is drafted from in ``slot``, or None for an unknown name.

        Showdown: the CPT listing for ``CPT``, the UTIL/FLEX listing otherwise; a
        player with only one of the two listings gets it for any slot.
        Classic: the player's only listing, whatever the slot.
        """
        if slot == CAPTAIN_SLOT and name in self._captain:
            return self._captain[name]
        return self._util_flex.get(name) or self._captain.get(name)

    def slots(self, name: str) -> tuple[str, ...]:
        """Every roster slot ``name`` is listed for, in salary-file order, without repeats.

        The tokens of each listing's "Roster Position" (``RB/FLEX`` gives ``RB``, ``FLEX``);
        empty for an unknown name.
        """
        return tuple(self._slots.get(name, []))

    @property
    def has_captain_slot(self) -> bool:
        """True when the salary file lists any player for the Captain slot."""
        return bool(self._captain)

    def owner(self, draftable_id: str) -> SlotListing | None:
        """The listing a draftable ID belongs to, or None."""
        return self._owners.get(draftable_id)

    def draftable_ids(self, name: str) -> frozenset[str]:
        """Every draftable ID the salary file lists ``name`` under; more than one when two players share the name."""
        return frozenset(self._ids.get(name, ()))
