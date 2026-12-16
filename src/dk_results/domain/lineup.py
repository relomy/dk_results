import unicodedata
from dataclasses import dataclass
from typing import Any

from dk_results.domain.sport import Sport

from .player import Player
from .slot_listings import SlotListings


class LineupParseError(ValueError):
    """Raised when a lineup references a player absent from the contest roster."""


@dataclass(frozen=True)
class LockedSlot:
    """A valid lineup slot whose player identity is not available yet."""

    pos: str
    name: str = "LOCKED 🔒"
    salary: int = 0
    game_info: str = ""
    team_abbv: str = ""
    ownership: float = 0.0
    fpts: float = 0.0
    value: float = 0.0


class SlotPlayer:
    """A pool player as held in one lineup slot.

    Carries only the slot's own label, salary and draftable ID; every other
    attribute reads through to the pool player, so stats applied to the pool
    after lineups are parsed show up in the slot.
    """

    __slots__ = ("_player", "draftable_id", "pos", "salary")

    def __init__(self, player: Player, pos: str, salary: int, draftable_id: str | None) -> None:
        self._player = player
        self.pos = pos
        self.salary = salary
        self.draftable_id = draftable_id

    def __getattr__(self, attr: str) -> Any:
        if attr == "_player":  # unset while unpickling; avoid recursing
            raise AttributeError(attr)
        return getattr(self._player, attr)

    def __repr__(self) -> str:
        return f"SlotPlayer({self._player.name}, {self.pos}, {self.salary})"


LineupSlot = Player | SlotPlayer | LockedSlot


def normalize_name(name: str) -> str:
    """Strip accents and surrounding whitespace from a given string."""
    stripped = "".join(c for c in unicodedata.normalize("NFD", name) if unicodedata.category(c) != "Mn")
    return stripped.strip()


def _slot_player(player: Player, position: str, slot_listings: SlotListings) -> Player | SlotPlayer:
    """The pool player as held in ``position``, with that slot's salary and draftable ID."""
    listing = slot_listings.listing(player.name, position)
    if listing is None:
        raise LineupParseError(f"No salary listing for lineup slot {position}: {player.name}")
    if position == player.pos and listing.salary == player.salary and listing.draftable_id == player.draftable_id:
        return player
    return SlotPlayer(player, position, listing.salary, listing.draftable_id)


def parse_lineup_string(
    sport_obj: Sport | type[Sport],
    players: dict[str, Player],
    lineup_str: str,
    slot_listings: SlotListings,
) -> list[LineupSlot]:
    """Parse lineup_str and return resolved players and explicit locked slots."""
    player_list: list[LineupSlot] = []

    splt = lineup_str.split(" ")

    # list comp for indices of positions in splt
    indices = [i for i, pos in enumerate(splt) if pos in sport_obj.positions]

    # list comp for ending indices in splt. for splicing, the second argument is exclusive
    end_indices = [indices[i] for i in range(1, len(indices))]

    # append size of splt as last index
    end_indices.append(len(splt))

    for i, index in enumerate(indices):
        name_slice = slice(index + 1, end_indices[i])
        pos_slice = slice(index, index + 1)
        name = splt[name_slice]
        position = splt[pos_slice][0]

        if "LOCKED" in name:
            player_list.append(LockedSlot(position))
        else:
            # self.logger.debug(name)
            name = " ".join(name)

            # ensure name doesn't have any weird characters
            name = normalize_name(name)

            if name in players:
                player_list.append(_slot_player(players[name], position, slot_listings))
            else:
                raise LineupParseError(f"Unresolved lineup slot {position}: {name}")

    # sort by DraftKings roster order (RB, RB, WR, WR, etc.), then name
    return sorted(
        player_list,
        key=lambda x: (sport_obj.positions.index(x.pos), x.name),
    )


class Lineup:
    """A representation of a list of Players"""

    def __init__(
        self,
        sport_obj: Sport | type[Sport],
        players: dict[str, Player],
        lineup_str: str,
        slot_listings: SlotListings,
    ) -> None:
        self.sport_obj = sport_obj
        self.players = players

        self.lineup: list[LineupSlot] = parse_lineup_string(self.sport_obj, self.players, lineup_str, slot_listings)

    def __str__(self) -> str:
        text = ""

        for player in self.lineup:
            text += f"{player.pos} {player.name} "

        return text
