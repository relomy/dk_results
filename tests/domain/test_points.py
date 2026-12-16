import logging
from decimal import Decimal

import pytest

from dk_results.domain.points import CAPTAIN_MULTIPLIER, base_points, points_per_thousand


def test_captain_multiplier_is_exact():
    assert Decimal("1.5") == CAPTAIN_MULTIPLIER


@pytest.mark.parametrize(
    ("captain", "base"),
    [
        (38.62, "25.75"),  # 25.75 * 1.5 = 38.625, half-even rounds to 38.62
        (22.88, "15.25"),  # 15.25 * 1.5 = 22.875, half-even rounds to 22.88
        (35.7, "23.8"),
        (12.15, "8.1"),
        (13.95, "9.3"),
        (0.0, "0"),
        (-38.62, "-25.75"),  # -25.75 * 1.5 = -38.625, half-even rounds to -38.62
        (-3.75, "-2.5"),
    ],
)
def test_base_points_recovers_the_unique_two_decimal_base(captain, base):
    assert Decimal(str(base_points(captain, CAPTAIN_MULTIPLIER, player="Any"))) == Decimal(base)


@pytest.mark.parametrize("points", [13.4, -2.5, 0.0])
def test_unit_multiplier_returns_points_unchanged(points):
    assert base_points(points, Decimal(1), player="Any") == points


def test_unmatched_value_warns_naming_the_player_and_returns_two_decimals(caplog):
    with caplog.at_level(logging.WARNING):
        result = base_points(1.01, CAPTAIN_MULTIPLIER, player="Odd Player")
    # Bases 0.67 and 0.68 give 1.00 and 1.02, so 1.01 is not a possible Captain value.
    assert result == 0.67
    assert "Odd Player" in caplog.text
    assert "1.01" in caplog.text


def test_matched_value_does_not_warn(caplog):
    with caplog.at_level(logging.WARNING):
        base_points(38.62, CAPTAIN_MULTIPLIER, player="Fine")
    assert caplog.text == ""


def test_points_per_thousand_is_zero_for_a_zero_salary():
    assert points_per_thousand(12.0, 0) == 0.0
