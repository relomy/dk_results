"""The one place production code reads the system clock, and the convention for how time flows.

**Rule:** an entry point (a CLI ``main``, a bot command handler, the start of a run or loop) reads
the clock once, with ``clock.now()``, and passes ``now: datetime.datetime`` (tz-aware) down as a value.
Internal functions and constructors take that value, with no default; only entry points call
``clock.now``. A ``Callable[[], datetime.datetime]`` is for the one case where time must advance
inside a call (a long-lived object, a retry loop), and the parameter says why in a comment.

Ruff's TID251 bans ``datetime.datetime.now``, ``datetime.datetime.utcnow``, ``datetime.date.today``
and ``time.time`` everywhere else (``time.monotonic`` is fine). The test suite locks :func:`now`
(``tests/clock_lock.py``).
"""

import datetime
from collections.abc import Callable

type Source = Callable[[datetime.tzinfo | None], datetime.datetime]

_source: Source = datetime.datetime.now


def now(tz: datetime.tzinfo | None = None) -> datetime.datetime:
    """The current time in ``tz`` (naive local time for ``None``), like ``datetime.datetime.now``."""
    return _source(tz)


def wall(moment: datetime.datetime, tz: datetime.tzinfo | None = None) -> datetime.datetime:
    """``moment`` as ``datetime.datetime.now(tz)`` would have read it: in ``tz``, or naive local time for ``None``."""
    return moment.astimezone().replace(tzinfo=None) if tz is None else moment.astimezone(tz)


def local_stamp(moment: datetime.datetime) -> str:
    """``moment`` as SQLite's ``datetime('now', 'localtime')`` writes it: naive system-local ``YYYY-MM-DD HH:MM:SS``."""
    return wall(moment).strftime("%Y-%m-%d %H:%M:%S")


def replace_source(source: Source) -> Source:
    """Swap the function :func:`now` reads, returning the previous one. The test lock's hook."""
    global _source
    previous, _source = _source, source
    return previous
