"""The test lock on the clock seam: ``dk_results.clock.now`` raises unless the test supplies synthetic time.

A test supplies it by passing ``now=`` to the code under test, or by running under ``fixed_clock(moment)``.
The lock swaps the seam's source once per session, so a production read costs the seam call and nothing
more; only a test that reads the clock pays for the check.
"""

import datetime
import os
import time
from collections.abc import Generator
from contextlib import contextmanager

from dk_results import clock


class RealClockRead(AssertionError):
    """A test read the real clock."""


def _locked_now(tz: datetime.tzinfo | None) -> datetime.datetime:
    raise RealClockRead(
        "Tests must not read the real clock. Fix: pass `now=` to the code under test, or wrap the test in "
        "`with fixed_clock(<aware datetime>):` (from tests.clock_lock)."
    )


REAL_NOW: clock.Source | None = None
"""The real source the lock replaced, once installed. Only ``tests/test_clock.py`` opts back in."""


def install() -> None:
    """Lock ``clock.now`` for the session. ``tests/conftest.py`` calls this once, before any test runs."""
    global REAL_NOW
    if REAL_NOW is None:
        REAL_NOW = clock.replace_source(_locked_now)


@contextmanager
def local_tz(name: str) -> Generator[None]:
    """Run with the system's local time zone set to ``name`` (an IANA name), restored on exit."""
    previous = os.environ.get("TZ")
    os.environ["TZ"] = name
    time.tzset()
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = previous
        time.tzset()


@contextmanager
def fixed_clock(moment: datetime.datetime) -> Generator[None]:
    """Run with ``clock.now`` fixed at ``moment`` (tz-aware): in ``tz`` for an aware read, local time for a naive one.

    Also usable as a decorator on a sync test. The lock is restored on exit.
    """

    def fixed(tz: datetime.tzinfo | None) -> datetime.datetime:
        return clock.wall(moment, tz)

    previous = clock.replace_source(fixed)
    try:
        yield
    finally:
        clock.replace_source(previous)
