"""The recap's rules: a week of contests in, the top line and awards out. No files, network or wording."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .results import Contest, Lineup, Result

MIN_COPIES = 10
"""Entries outside the group that must share a lineup for it to be "most copied"."""


class Kind(Enum):
    BEST_LINEUP = "best_lineup"
    MOST_COPIED = "most_copied"
    SWEATIEST_CASH = "sweatiest_cash"
    CLOSEST_MISS = "closest_miss"
    LONE_WOLF = "lone_wolf"
    CASHED = "cashed"


@dataclass(frozen=True)
class Player:
    name: str
    points: float | None


@dataclass(frozen=True)
class Award:
    """One award. ``result`` is the winner (for Lone wolf, the loner's result).

    ``margin`` is the points over the best unpaid score (Sweatiest cash) or under the lowest paid
    score (Closest miss). ``group`` and ``player`` are Lone wolf's: the shared result, and the best
    player only the loner had (they won) or the best they left out (they lost).
    """

    kind: Kind
    result: Result
    margin: float | None = None
    group: Result | None = None
    player: Player | None = None


@dataclass(frozen=True)
class Recap:
    """The week in numbers: the group's entries, how many cashed, how many got back more than they cost."""

    entries: int
    cashed: int
    ahead: int
    awards: tuple[Award, ...]


def _order(result: Result) -> tuple:
    """Settles equal scores the same way every run."""
    return result.contest.start, result.contest.dk_id, result.friends


def _best(results: Iterable[Result], score: Callable[[Result], Any]) -> Result | None:
    return min(results, key=lambda result: (score(result), _order(result)), default=None)


@dataclass(frozen=True)
class _Week:
    contests: Sequence[Contest]
    used: set[tuple[int, Lineup]]

    def unused(self) -> list[tuple[Contest, Result]]:
        return [(c, r) for c in self.contests for r in c.results if r.key not in self.used]

    def best_lineup(self) -> Award | None:
        candidates = (r for _, r in self.unused() if r.others == 0 and r.returned > 1)
        result = _best(candidates, lambda r: r.rank / r.field_size)
        return Award(Kind.BEST_LINEUP, result) if result else None

    def most_copied(self) -> Award | None:
        candidates = (r for _, r in self.unused() if r.others >= MIN_COPIES)
        result = _best(candidates, lambda r: -r.others)
        return Award(Kind.MOST_COPIED, result) if result else None

    def _by_margin(self, kind: Kind, margins: list[tuple[float, Result]]) -> Award | None:
        if not margins:
            return None
        margin, result = min(margins, key=lambda pair: (pair[0], _order(pair[1])))
        return Award(kind, result, margin=margin)

    def sweatiest_cash(self) -> Award | None:
        margins = [
            (round(r.points - c.best_unpaid, 2), r)
            for c, r in self.unused()
            if r.returned > 1 and c.best_unpaid is not None
        ]
        return self._by_margin(Kind.SWEATIEST_CASH, margins)

    def closest_miss(self) -> Award | None:
        margins = [(round(c.lowest_paid - r.points, 2), r) for c, r in self.unused() if not r.cashed]
        return self._by_margin(Kind.CLOSEST_MISS, margins)

    def lone_wolf(self) -> Award | None:
        pairs = [
            (contest, lone, shared)
            for contest in self.contests
            for lone, shared in _lone_pairs(contest)
            if lone.key not in self.used and shared.key not in self.used
        ]
        if not pairs:
            return None
        contest, lone, shared = min(
            pairs, key=lambda p: (-abs(p[1].returned - p[2].returned), _order(p[1]), _order(p[2]))
        )
        return Award(Kind.LONE_WOLF, lone, group=shared, player=_difference(contest, lone, shared))

    def cashed(self) -> Award | None:
        result = _best((r for _, r in self.unused() if r.cashed and r.returned < 1), lambda r: r.returned)
        return Award(Kind.CASHED, result) if result else None


def _lone_pairs(contest: Contest) -> list[tuple[Result, Result]]:
    """(loner, shared) results where one side came out ahead and the other lost money."""
    loners = [r for r in contest.results if len(r.members) == 1]
    shared = [r for r in contest.results if len(r.members) >= 2]
    return [
        (lone, group)
        for lone in loners
        for group in shared
        if not lone.members & group.members
        and min(lone.returned, group.returned) < 1 < max(lone.returned, group.returned)
    ]


def _difference(contest: Contest, lone: Result, shared: Result) -> Player | None:
    """The highest scorer only the winning loner had, or the highest the losing loner left out."""
    names = lone.names - shared.names if lone.returned > 1 else shared.names - lone.names
    points = contest.player_points
    if not names:
        return None
    name = min(names, key=lambda n: (-points.get(n, float("-inf")), n))
    return Player(name, points.get(name))


def _give_awards(week: _Week) -> tuple[Award, ...]:
    """Each award in order; a result that won one cannot win another."""
    awards: list[Award] = []
    for give in (
        week.best_lineup,
        week.most_copied,
        week.sweatiest_cash,
        week.closest_miss,
        week.lone_wolf,
        week.cashed,
    ):
        if award := give():
            awards.append(award)
            week.used.add(award.result.key)
            if award.group:
                week.used.add(award.group.key)
    return tuple(awards)


def build_recap(contests: Sequence[Contest]) -> Recap | None:
    """The week's recap, or None when the group had no entries."""
    results = [result for contest in contests for result in contest.results]
    if not results:
        return None
    return Recap(
        entries=sum(r.entries for r in results),
        cashed=sum(r.entries for r in results if r.cashed),
        ahead=sum(r.entries for r in results if r.returned > 1),
        awards=_give_awards(_Week(contests, set())),
    )
