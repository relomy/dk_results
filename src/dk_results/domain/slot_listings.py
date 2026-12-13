"""Which salary-file listing a roster slot draws on.

DraftKings lists every Showdown player twice, once priced for the Captain slot
(``CPT``) and once for the UTIL/FLEX slots, each with its own draftable ID. The
person-level pool keeps one row per name; ``SlotListings`` keeps both listings so
a slot can be resolved to the right salary and draftable ID.
"""

CAPTAIN_SLOT = "CPT"


class SlotListings:
    """Salary-file listings by player name and slot, built from the "Roster Position" column."""

    def __init__(self) -> None:
        self._captain: dict[str, tuple[str | None, int]] = {}
        self._other: dict[str, tuple[str | None, int]] = {}
        self._owners: dict[str, tuple[str, str]] = {}

    def add(self, name: str, roster_position: str, draftable_id: str | None, salary: int) -> None:
        """Record one salary-file row."""
        slot = roster_position.strip()
        listing = (draftable_id, salary)
        if slot == CAPTAIN_SLOT:
            self._captain[name] = listing
        else:
            self._other[name] = listing
        if draftable_id:
            self._owners[draftable_id] = (name, slot)

    def entry(self, name: str, slot: str) -> tuple[str | None, int] | None:
        """The ``(draftable_id, salary)`` listing for ``name`` in ``slot``, or None for an unknown name.

        Showdown: the CPT listing for ``CPT``, the UTIL/FLEX listing otherwise.
        Classic: the player's only listing, whatever the slot.
        """
        if slot == CAPTAIN_SLOT and name in self._captain:
            return self._captain[name]
        return self._other.get(name) or self._captain.get(name)

    def owner(self, draftable_id: str) -> tuple[str, str] | None:
        """The ``(name, slot)`` a draftable ID was listed for, or None; the slot is ``CPT`` or the roster position."""
        return self._owners.get(draftable_id)
