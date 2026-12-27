"""Turning points: where a VIP crossed the cash line or the margin over it moved most."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from dk_results.contest_replay.models import MAX_STEPS, MAX_TURNING_POINTS, SwingKind
from dk_results.contest_replay.timeline import PlayerState, Slot, Step

HOLD_STEPS = 3
MIN_SPACING = 4
# The smallest margin change, in fantasy points, worth naming: about one scoring play that matters.
DEFAULT_MIN_SWING = 8.0
MIN_SWING_BY_SPORT = {"nflshowdown": 10.0, "cfb": 10.0, "mlb": 10.0, "mlbshowdown": 10.0, "nbashowdown": 10.0}


@dataclass(frozen=True)
class Swing:
    """A margin change ending at ``step``, measured from the previous step with a known margin."""

    step: int
    previous: int
    delta: float
    margin: float
    kind: SwingKind


def margins(steps: Sequence[Step], entry_key: str) -> list[float | None]:
    """VIP points minus the cash line per step; None without both, or before the line has any points."""
    result: list[float | None] = []
    for step in steps:
        vip = step.vips.get(entry_key)
        if vip is None or vip.points is None or not step.cash_points:
            result.append(None)
        else:
            result.append(round(vip.points - step.cash_points, 2))
    return result


def _holds(values: Sequence[float | None], step: int, in_cash: bool, ends_final: bool) -> bool:
    """Whether the side holds for ``HOLD_STEPS`` known margins, or for all that are left of a finished contest."""
    following = [m for m in values[step + 1 :] if m is not None][:HOLD_STEPS]
    return (ends_final or len(following) == HOLD_STEPS) and all((m >= 0) == in_cash for m in following)


def _swings(values: Sequence[float | None], min_swing: float, ends_final: bool) -> tuple[list[Swing], list[Swing]]:
    """(crossings that held, other changes of at least ``min_swing``)."""
    crossings: list[Swing] = []
    changes: list[Swing] = []
    previous: tuple[int, float] | None = None
    side: bool | None = None
    for step, margin in enumerate(values):
        if margin is None:
            continue
        if previous is not None:
            before, last_margin = previous
            delta = round(margin - last_margin, 2)
            in_cash = margin >= 0
            if in_cash != side and _holds(values, step, in_cash, ends_final):
                side = in_cash
                crossings.append(Swing(step, before, delta, margin, "into_cash" if in_cash else "out_of_cash"))
            elif abs(delta) >= min_swing:
                changes.append(Swing(step, before, delta, margin, "gain" if delta > 0 else "loss"))
        else:
            side = margin >= 0
        previous = step, margin
    return crossings, changes


def turning_points(values: Sequence[float | None], sport: str, ends_final: bool) -> list[Swing]:
    """At most ``MAX_TURNING_POINTS``, crossings first then the largest changes, in step order.

    They are at least ``MIN_SPACING`` steps apart, scaled up when the steps will be thinned.
    """
    spacing = max(MIN_SPACING, math.ceil(MIN_SPACING * len(values) / MAX_STEPS))
    crossings, changes = _swings(values, MIN_SWING_BY_SPORT.get(sport, DEFAULT_MIN_SWING), ends_final)
    chosen: list[Swing] = []
    for group in (crossings, changes):
        for swing in sorted(group, key=lambda s: (-abs(s.delta), s.step)):
            if len(chosen) < MAX_TURNING_POINTS and all(abs(swing.step - c.step) >= spacing for c in chosen):
                chosen.append(swing)
    return sorted(chosen, key=lambda s: s.step)


def _gains(before: Mapping[str, PlayerState], now: Mapping[str, PlayerState]) -> dict[str, float]:
    """Points each player scored between two steps, for those who scored any."""
    gains: dict[str, float] = {}
    for key, state in now.items():
        old = before.get(key)
        if old is None or state.points is None or old.points is None:
            continue
        if state.points > old.points:
            gains[key] = round(state.points - old.points, 2)
    return gains


def _weights(
    gains: Mapping[str, float], slots: Sequence[Slot], ownership: Mapping[str, float | None], up: bool
) -> dict[str, float]:
    """How much each gain explains a swing: up, the VIP's own players; down, the ones the VIP didn't have."""
    rostered = {slot.player_key: slot.multiplier for slot in slots if slot.player_key}
    if up:
        return {key: gain * rostered[key] for key, gain in gains.items() if key in rostered}
    return {key: gain * (ownership.get(key) or 0) for key, gain in gains.items() if key not in rostered}


def explaining_player(
    steps: Sequence[Step], swing: Swing, slots: Sequence[Slot], ownership: Mapping[str, float | None]
) -> tuple[str, float, bool] | None:
    """(player_key, points gained, rostered) behind ``swing``, or None when no player's gain explains it or the
    VIP's lineup is not known yet.

    On the way up: the rostered player who gained most, Captain multiplier counted. On the way down: the player
    the VIP didn't have whose gain times ownership was largest.
    """
    if not slots:
        return None
    gains = _gains(steps[swing.previous].players, steps[swing.step].players)
    up = swing.delta > 0
    weights = _weights(gains, slots, ownership, up)
    key = max(sorted(weights), key=weights.__getitem__, default=None)
    if key is None or weights[key] <= 0:
        return None
    return key, gains[key], up
