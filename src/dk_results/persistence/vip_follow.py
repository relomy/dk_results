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

# Among marked contests: the newest Eastern start day, then the earliest start, so a sport stays with
# the first until it finishes. Unmarked contests are left to the order that follows.
_ORDER = (
    "vip_followed DESC, "
    "CASE WHEN vip_followed THEN eastern_day(start_date) END DESC, "
    "CASE WHEN vip_followed THEN start_date END ASC, "
)


def _eastern_day(stamp: str) -> str | None:
    """The Eastern date of a stored (naive system-local) start time, ``None`` when it cannot be read."""
    try:
        return datetime.datetime.fromisoformat(str(stamp)).astimezone(_EASTERN).date().isoformat()
    except ValueError:
        return None


def followed_first(conn: sqlite3.Connection) -> str:
    """The leading ``ORDER BY`` terms that put followed contests first.

    Empty on a database that does not have the column yet: only the writers add it
    (``ContestDatabase.ensure_schema``), and a reader may open the database before them.
    """
    if not any(row[1] == "vip_followed" for row in conn.execute('PRAGMA table_info("contests")')):
        return ""
    conn.create_function("eastern_day", 1, _eastern_day, deterministic=True)
    return _ORDER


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
