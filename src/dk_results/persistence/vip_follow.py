"""The followed VIP contest: the ``contests.vip_followed`` mark and the order it gives the live reads.

The VIP scan marks the contest a sport's upcoming alerts are about while that contest has a VIP.
The mark is kept once the contest locks, and every read that picks a started contest puts marked
contests first.
"""

import datetime
import logging
import sqlite3
from zoneinfo import ZoneInfo

from dk_results import clock

logger = logging.getLogger(__name__)

_EASTERN = ZoneInfo("America/New_York")

# Marked contests first, the newest Eastern start day first. Unmarked ones are left to the order that follows.
_MARKED_DAY = "vip_followed DESC, CASE WHEN vip_followed THEN eastern_day(start_date) END DESC, "
# Among a day's marked contests, live: the earliest start, so a sport stays with the first until it finishes.
_LIVE_ORDER = _MARKED_DAY + "CASE WHEN vip_followed THEN start_date END ASC, "
# Completed: one still unfinished, so no other stands in for it, else the one that finished last, the
# contest the sport followed to the end.
_COMPLETED_ORDER = (
    _MARKED_DAY + "CASE WHEN vip_followed THEN status IS NOT 'COMPLETED' END DESC, "
    "CASE WHEN vip_followed THEN completed_at END DESC, "
)


def _eastern_day(stamp: str) -> str | None:
    """The Eastern date of a stored (naive system-local) start time, ``None`` when it cannot be read."""
    try:
        return datetime.datetime.fromisoformat(str(stamp)).astimezone(_EASTERN).date().isoformat()
    except ValueError:
        return None


def _has_mark(conn: sqlite3.Connection) -> bool:
    """Whether the database has the column: only the writers add it (``ContestDatabase.ensure_schema``)."""
    return any(row[1] == "vip_followed" for row in conn.execute('PRAGMA table_info("contests")'))


def _marked_first(conn: sqlite3.Connection, order: str) -> str:
    if not _has_mark(conn):
        return ""
    conn.create_function("eastern_day", 1, _eastern_day, deterministic=True)
    return order


def followed_live_first(conn: sqlite3.Connection) -> str:
    """The leading ``ORDER BY`` terms that put followed contests first among live ones.

    Empty on a database without the column, which a reader may open before the writers have added it.
    """
    return _marked_first(conn, _LIVE_ORDER)


def followed_completed_first(conn: sqlite3.Connection) -> str:
    """``followed_live_first`` for the reads of completed contests."""
    return _marked_first(conn, _COMPLETED_ORDER)


def followed_upcoming(conn: sqlite3.Connection, sport: str, now: datetime.datetime) -> tuple | None:
    """The sport's marked contest still to start, as (dk_id, name, draft_group, positions_paid, start_date).

    ``None`` if none or on SQLite error.
    """
    try:
        if not _has_mark(conn):
            return None
        return conn.execute(
            "SELECT dk_id, name, draft_group, positions_paid, start_date FROM contests "
            "WHERE sport=? AND vip_followed AND start_date > ? AND completed=0",
            (sport, clock.local_stamp(now)),
        ).fetchone()
    except sqlite3.Error:
        logger.exception("sqlite error in followed_upcoming()")
        return None


def follow_upcoming(conn: sqlite3.Connection, sport: str, dk_id: int | None, now: datetime.datetime) -> None:
    """Make ``dk_id`` the only marked contest of ``sport`` still to start at ``now``; ``None`` marks none.

    One statement, so the old mark never outlives the new one. Contests already started keep theirs.
    """
    cur = conn.execute(
        "UPDATE contests SET vip_followed = (dk_id IS ?) "
        "WHERE sport=? AND start_date > ? AND vip_followed != (dk_id IS ?)",
        (dk_id, sport, clock.local_stamp(now), dk_id),
    )
    conn.commit()
    if cur.rowcount:
        logger.info("vip_follow sport=%s dk_id=%s", sport, dk_id)
