"""Minutes left in a live Competition, from the clock in its draftables ``competitionAttributes``.

DraftKings does not document these attribute IDs. They were inferred on 2026-12-27 by comparing
live payloads with Scorecards (issue #497): 8 is the period, 10 the minutes and 11 the seconds
left in it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple

_PERIOD = 8
_MINUTES = 10
_SECONDS = 11


class _Format(NamedTuple):
    periods: int
    period_minutes: int
    overtime_minutes: int


# NFL overtime is 10 minutes in the regular season and 15 in the playoffs; the longer one bounds it.
_FORMATS = {"NBA": _Format(4, 12, 5), "NFL": _Format(4, 15, 15)}


def _whole_number(text: str | None) -> int | None:
    return int(text) if text is not None and text.isascii() and text.isdigit() else None


def _clock_seconds(attributes: Mapping[int, str]) -> int | None:
    minutes, seconds = (_whole_number(attributes.get(key)) for key in (_MINUTES, _SECONDS))
    if minutes is None or seconds is None or seconds > 59:
        return None
    return minutes * 60 + seconds


def minutes_remaining(sport: str | None, attributes: Mapping[int, str]) -> float | None:
    """Game minutes left, to two decimals; in overtime, the minutes left in that period.

    ``None`` for a sport with no known format, or when the period or the clock is missing,
    unreadable or out of range for the period.
    """
    game = _FORMATS.get(sport or "")
    period = _whole_number(attributes.get(_PERIOD))
    clock = _clock_seconds(attributes)
    if game is None or period is None or period < 1 or clock is None:
        return None
    length = game.period_minutes if period <= game.periods else game.overtime_minutes
    if clock > length * 60:
        return None
    later_periods = max(game.periods - period, 0)
    return round((later_periods * game.period_minutes * 60 + clock) / 60, 2)
