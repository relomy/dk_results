"""Slot point multipliers and the base points behind a multiplied value."""

import logging
from decimal import ROUND_HALF_EVEN, Decimal

logger = logging.getLogger(__name__)

CAPTAIN_MULTIPLIER = Decimal("1.5")

_CENT = Decimal("0.01")


def base_points(points: float, multiplier: Decimal, *, player: str) -> float:
    """Return the base (unmultiplied) points behind ``points`` scored with ``multiplier``.

    DraftKings reports multiplied points rounded half-to-even to 2 decimals, and
    for a 1.5 multiplier exactly one 2-decimal base reproduces any such value.
    When none does, the value is not a DraftKings Captain value: warn and return
    the division quantized to 2 decimals.
    """
    if multiplier == 1:
        return points
    target = Decimal(str(points)).quantize(_CENT)
    centre = int((target / multiplier * 100).to_integral_value())
    for cents in (centre, centre - 1, centre + 1):
        candidate = Decimal(cents) / 100
        if (candidate * multiplier).quantize(_CENT, rounding=ROUND_HALF_EVEN) == target:
            return float(candidate)
    logger.warning("No 2-decimal base points for %s: %s is not a multiple of %s", player, points, multiplier)
    return float((target / multiplier).quantize(_CENT, rounding=ROUND_HALF_EVEN))


def points_per_thousand(points: float, salary: int) -> float:
    """Points per $1000 of salary; 0 when nothing was scored or the salary is 0.

    ``Player.update_stats`` calls this, so it no longer raises on a zero salary.
    """
    return points / (salary / 1000) if points > 0 and salary else 0.0
