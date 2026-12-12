import datetime

import pytest

from dk_results.services.snapshot_v3 import pipeline
from dk_results.services.snapshot_v3.normalize import (
    is_live_time_status,
    normalize_name,
    slug,
    to_float,
    to_int,
    to_utc_iso,
)


def test_to_utc_iso_normalizes_naive_eastern_datetime() -> None:
    value = datetime.datetime(2026, 2, 14, 12, 30, 45)

    assert to_utc_iso(value) == "2026-02-14T17:30:45Z"


def test_to_utc_iso_normalizes_aware_utc_datetime() -> None:
    value = datetime.datetime(2026, 2, 14, 12, 30, 45, tzinfo=datetime.UTC)

    assert to_utc_iso(value) == "2026-02-14T12:30:45Z"


def test_to_float_parses_currency_string() -> None:
    assert to_float("$10,300.50") == 10300.50


def test_to_int_rejects_non_integer_float() -> None:
    assert to_int(12.5) is None


def test_normalize_name_and_slug() -> None:
    assert normalize_name("  LeBron James  ") == "lebron james"
    assert slug("  LeBron James  ") == "lebron-james"


@pytest.mark.parametrize(
    ("time_status", "expected"),
    [
        ("12", True),
        ("0", False),
        ("In Progress", True),
        ("Final", False),
        ("2:15", True),
        ("scheduled", False),
        ("--", False),
        ("", False),
    ],
)
def test_is_live_time_status_reads_minutes_or_status_text(time_status, expected) -> None:
    assert is_live_time_status(time_status) is expected


def test_pipeline_exports_default_standings_limit() -> None:
    assert isinstance(pipeline.DEFAULT_STANDINGS_LIMIT, int)
    assert pipeline.DEFAULT_STANDINGS_LIMIT > 0


def test_pipeline_normalize_sport_name_accepts_known_sport() -> None:
    assert pipeline.normalize_sport_name("nba") == "NBA"


def test_pipeline_normalize_sport_name_rejects_unknown_sport() -> None:
    with pytest.raises(ValueError, match="Unsupported sport"):
        pipeline.normalize_sport_name("invalid-sport")
