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
    """A pool player as held in one lineup slot, read-only.

    The slot carries its own label, salary and draftable ID (the listing it was
    drafted under, such as the Captain listing). Every other field is a read-only
    view of the pool player, so stats applied to the pool after lineups are parsed
    show up in the slot. None of the pool player's methods are exposed.

    Slots report person-level stats from the pool: ``ownership`` is summed across
    the person's CPT and FLEX/UTIL rows, and ``fpts`` and ``value`` are the person's,
    not scaled by the Captain multiplier or priced at the slot's salary. The Captain
    multiplier is tracked separately (issues #388 and #64).
    """

    __slots__ = ("_player", "draftable_id", "pos", "salary")

    def __init__(self, player: Player, pos: str, salary: int, draftable_id: str | None) -> None:
        object.__setattr__(self, "_player", player)
        object.__setattr__(self, "pos", pos)
        object.__setattr__(self, "salary", salary)
        object.__setattr__(self, "draftable_id", draftable_id)

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError(f"{type(self).__name__} is read-only")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"{type(self).__name__} is read-only")

    def __getstate__(self) -> tuple[Player, str | None, str, int]:
        return self._player, self.draftable_id, self.pos, self.salary

    def __setstate__(self, state: tuple[Player, str | None, str, int]) -> None:
        for name, value in zip(self.__slots__, state, strict=True):
            object.__setattr__(self, name, value)

    @property
    def name(self) -> str:
        return self._player.name

    @property
    def team_abbv(self) -> str:
        return self._player.team_abbv

    @property
    def game_info(self) -> str:
        return self._player.game_info

    @property
    def matchup_info(self) -> str:
        return self._player.matchup_info

    @property
    def ownership(self) -> float:
        return self._player.ownership

    @property
    def fpts(self) -> float:
        return self._player.fpts

    @property
    def value(self) -> float:
        return self._player.value

    def __str__(self) -> str:
        return (
            f"[Player] {self.pos} {self.name} Sal: ${self.salary} - {self.ownership:.4f} - {self.fpts} pts "
            f"Game_Info: {self.game_info} Team_Abbv: {self.team_abbv}"
        )

    def __repr__(self) -> str:
        return f"SlotPlayer({self.name}, {self.pos}, {self.salary})"


LineupSlot = SlotPlayer | LockedSlot


def normalize_name(name: str) -> str:
    """Strip accents and surrounding whitespace from a given string."""
    stripped = "".join(c for c in unicodedata.normalize("NFD", name) if unicodedata.category(c) != "Mn")
    return stripped.strip()


def _slot_player(player: Player, position: str, slot_listings: SlotListings) -> SlotPlayer:
    """The pool player as held in ``position``, with that slot's salary and draftable ID."""
    listing = slot_listings.listing(player.name, position)
    if listing is None:
        raise LineupParseError(f"No salary listing for lineup slot {position}: {player.name}")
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
