"""One contest's saved standings, reduced to what the recap needs about the group.

A **result** is one lineup in one contest: friends who played the same lineup share it.
"""

from __future__ import annotations

import datetime
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction

from dk_results.domain.lineup import normalize_name
from dk_results.domain.points import base_points
from dk_results.domain.slot_listings import CAPTAIN_SLOT
from dk_results.domain.sport import Sport

LineupKey = frozenset[tuple[str, str]]
"""(slot, player name) pairs: two lineups are the same when these are."""

_ENTRY_SUFFIX = re.compile(r"\s*\(\d+/\d+\)$")


@dataclass(frozen=True)
class ContestInfo:
    """The contest database's facts about one contest."""

    dk_id: int
    sport: type[Sport]
    name: str
    start: datetime.datetime
    paid_places: int


@dataclass(frozen=True)
class Result:
    """One lineup the group played in one contest.

    ``members`` holds the friends' lower-cased usernames, ``friends`` their display names (sorted) and
    ``entries`` counts their entries: one friend can hold several with the same lineup.
    ``returned`` is the share of the entry fee that came back, 0 to 2. ``others`` counts entries outside
    the group with the same lineup.
    """

    contest: ContestInfo
    field_size: int
    lineup: LineupKey
    members: frozenset[str]
    friends: tuple[str, ...]
    entries: int
    rank: int
    tied: int
    points: float
    returned: Fraction
    others: int

    @property
    def key(self) -> tuple[int, LineupKey]:
        return self.contest.dk_id, self.lineup

    @property
    def cashed(self) -> bool:
        return self.rank <= self.contest.paid_places

    @property
    def ahead(self) -> bool:
        """Got back more than it cost."""
        return self.returned > 1

    @property
    def captain(self) -> str | None:
        return next((name for slot, name in self.lineup if slot == CAPTAIN_SLOT), None)

    @property
    def names(self) -> frozenset[str]:
        return frozenset(name for _slot, name in self.lineup)


@dataclass(frozen=True)
class Contest:
    """One finished contest: the group's results and what they are measured against."""

    info: ContestInfo
    results: tuple[Result, ...]
    lowest_paid: float
    best_unpaid: float | None
    player_points: Mapping[str, float]


def parse_lineup(sport: type[Sport], text: str) -> LineupKey:
    """The (slot, player) pairs of a standings ``Lineup`` cell; empty for an entry with no lineup."""
    tokens = text.split()
    starts = [index for index, token in enumerate(tokens) if token in sport.positions]
    ends = [*starts, len(tokens)][1:]
    return frozenset(
        (tokens[start], normalize_name(" ".join(tokens[start + 1 : end])))
        for start, end in zip(starts, ends, strict=True)
    )


def returned_share(rank: int, tied: int, paid_places: int) -> Fraction:
    """The share of the entry a double-up gives back: entries tied over the last paid place split what is left."""
    return 2 * max(Fraction(0), min(Fraction(1), Fraction(paid_places - rank + 1, tied)))


def _player_points(sport: type[Sport], rows: Sequence[Sequence[str]]) -> dict[str, float]:
    """Each player's unmultiplied points, from a non-Captain row when there is one."""
    plain: dict[str, float] = {}
    captain: dict[str, float] = {}
    for row in rows:
        if len(row) < 11 or not row[7].strip() or not row[10].strip():
            continue
        name, slot, points = normalize_name(row[7]), row[8].strip(), float(row[10])
        multiplier = sport.slot_multiplier(slot)
        if multiplier == 1:
            plain[name] = points
        else:
            captain[name] = base_points(points, multiplier, player=name)
    return captain | plain


@dataclass(frozen=True)
class _Entry:
    name: str
    rank: int
    points: float
    lineup: LineupKey


def _entries(sport: type[Sport], rows: Sequence[Sequence[str]]) -> list[_Entry]:
    return [
        _Entry(
            _ENTRY_SUFFIX.sub("", row[2].strip()).lower(),
            int(row[0]),
            float(row[4] or 0),
            parse_lineup(sport, row[5]),
        )
        for row in rows
        if len(row) >= 6 and row[0].strip()
    ]


def _results(
    info: ContestInfo, entries: Sequence[_Entry], mine: Mapping[LineupKey, Sequence[_Entry]], group: Mapping[str, str]
) -> tuple[Result, ...]:
    """``mine`` (the group's entries by lineup) measured against the whole field."""
    tied = Counter(entry.rank for entry in entries)
    played = Counter(entry.lineup for entry in entries)
    return tuple(
        Result(
            contest=info,
            field_size=len(entries),
            lineup=lineup,
            members=frozenset(entry.name for entry in same),
            friends=tuple(sorted((group[name] for name in {entry.name for entry in same}), key=str.casefold)),
            entries=len(same),
            rank=same[0].rank,
            tied=tied[same[0].rank],
            points=same[0].points,
            returned=returned_share(same[0].rank, tied[same[0].rank], info.paid_places),
            # Entries that never set a lineup copied no one.
            others=played[lineup] - len(same) if lineup else 0,
        )
        for lineup, same in mine.items()
    )


def read_contest(info: ContestInfo, rows: Sequence[Sequence[str]], group: Mapping[str, str]) -> Contest | None:
    """The contest from its standings CSV ``rows`` (header first); None when no one in ``group`` is entered."""
    entries = _entries(info.sport, rows[1:])
    mine: dict[LineupKey, list[_Entry]] = {}
    for entry in entries:
        if entry.name in group:
            mine.setdefault(entry.lineup, []).append(entry)
    if not mine:
        return None

    results = _results(info, entries, mine, group)
    return Contest(
        info=info,
        results=results,
        lowest_paid=min(entry.points for entry in entries if entry.rank <= info.paid_places),
        best_unpaid=max((entry.points for entry in entries if entry.rank > info.paid_places), default=None),
        player_points=_player_points(info.sport, rows[1:]),
    )
