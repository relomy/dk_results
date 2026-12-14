"""The clock seam, its helpers, and the test lock on it (``tests/clock_lock.py``)."""

import datetime
import time
from collections.abc import Iterator
from zoneinfo import ZoneInfo

import pytest

from dk_results import clock
from tests import clock_lock
from tests.clock_lock import RealClockRead, fixed_clock

MOMENT = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)


@pytest.fixture
def real_clock() -> Iterator[None]:
    """Opt a test in to the real system clock. Only ``test_the_seam_reads_the_system_clock`` uses it."""
    assert clock_lock.REAL_NOW is not None
    locked = clock.replace_source(clock_lock.REAL_NOW)
    yield
    clock.replace_source(locked)


def test_the_seam_reads_the_system_clock(real_clock: None) -> None:
    read = clock.now(datetime.UTC)

    assert abs(read.timestamp() * 1e9 - time.time_ns()) < 5e9
    assert read.tzinfo is datetime.UTC
    assert clock.now().tzinfo is None


def test_a_read_without_synthetic_time_fails_at_any_time_of_day() -> None:
    with pytest.raises(RealClockRead, match=r"pass `now=`.*fixed_clock"):
        clock.now(datetime.UTC)


def test_fixed_clock_supplies_the_moment_in_the_requested_zone() -> None:
    with fixed_clock(MOMENT):
        assert clock.now(datetime.UTC) == MOMENT
        assert clock.now(ZoneInfo("America/New_York")).isoformat() == "2026-12-14T07:00:00-05:00"
        assert clock.now() == clock.wall(MOMENT)


def test_fixed_clock_restores_the_lock_on_exit() -> None:
    with fixed_clock(MOMENT):
        clock.now(datetime.UTC)

    with pytest.raises(RealClockRead):
        clock.now(datetime.UTC)


def test_wall_matches_datetime_now_for_a_zone_and_for_local_time() -> None:
    assert clock.wall(MOMENT, ZoneInfo("Asia/Tokyo")).isoformat() == "2026-12-14T21:00:00+09:00"
    assert clock.wall(MOMENT).tzinfo is None
    assert clock.wall(MOMENT) == MOMENT.astimezone().replace(tzinfo=None)


def test_local_stamp_is_sqlites_localtime_format() -> None:
    assert clock.local_stamp(MOMENT) == MOMENT.astimezone().strftime("%Y-%m-%d %H:%M:%S")
