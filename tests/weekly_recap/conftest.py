"""Builders for the weekly recap: standings rows and parsed contests with invented usernames."""

import datetime
from collections.abc import Callable, Mapping, Sequence

import pytest

from dk_results.domain.sport import require_sport
from dk_results.weekly_recap import Contest, ContestInfo, build_recap, read_contest

GROUP = {name: name for name in ("ana_test", "bo_test", "cy_test", "di_test")}
HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup", "", "Player", "Roster Position"]
HEADER += ["%Drafted", "FPTS"]

Entry = tuple[str, float, str]
PlayerRow = tuple[str, str, float]


def _standings(entries: Sequence[Entry], players: Sequence[PlayerRow], time_remaining: str) -> list[list[str]]:
    ordered = sorted(entries, key=lambda entry: -entry[1])
    scores = [points for _name, points, _lineup in ordered]
    rows = [HEADER]
    for index, (name, points, lineup) in enumerate(ordered):
        rank = scores.index(points) + 1
        row = [str(rank), str(index), name, time_remaining, str(points), lineup, ""]
        rows.append(row)
    for row, (player, slot, points) in zip(rows[1:], players, strict=False):
        row += [player, slot, "10%", str(points)]
    return [row + [""] * (len(HEADER) - len(row)) for row in rows]


def _others(count: int, points: float, lineup: str = "") -> list[Entry]:
    """``count`` entries from outside the group, each with its own lineup unless one is given."""
    return [(f"other{points}_{n}", points, lineup or f"PG Filler {points} {n}") for n in range(count)]


def _contest(
    entries: Sequence[Entry],
    *,
    paid: int,
    dk_id: int = 1,
    sport: str = "NBA",
    name: str = "NBA Double Up",
    day: int = 5,
    players: Sequence[PlayerRow] = (),
    group: Mapping[str, str] = GROUP,
) -> Contest:
    info = ContestInfo(dk_id, require_sport(sport), name, datetime.datetime(2027, 1, day, 19), paid)
    contest = read_contest(info, _standings(entries, players, "0"), group)
    assert contest is not None
    return contest


@pytest.fixture
def contest() -> Callable[..., Contest]:
    return _contest


@pytest.fixture
def others() -> Callable[..., list[Entry]]:
    return _others


@pytest.fixture
def standings() -> Callable[..., list[list[str]]]:
    return _standings


@pytest.fixture
def recap_of():
    """`build_recap` for contests the group did enter."""

    def build(contests):
        recap = build_recap(contests)
        assert recap is not None
        return recap

    return build
