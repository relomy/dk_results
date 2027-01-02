"""The ``completed_at`` text of a finished contest, and the primary contests that finished lately."""

import datetime
import logging
import sqlite3

from dk_results.domain.sport import Sport
from dk_results.persistence.vip_follow import followed_completed_first

logger = logging.getLogger(__name__)

COMPLETED_STATUS = "COMPLETED"
CANCELLED_STATUS = "CANCELLED"

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# How long after its completed-at a COMPLETED contest stays in the snapshot
# feed for a sport with no live contest (ADR-0015).
COMPLETION_WINDOW = datetime.timedelta(hours=18)


def format_utc(moment: datetime.datetime) -> str:
    """Render a tz-aware moment as the fixed-width UTC text used for ``completed_at``.

    Raises ``ValueError`` for a naive moment: ``astimezone()`` would silently read it as
    host-local time and shift both the stamp and the window cutoff by the UTC offset.
    """
    if moment.tzinfo is None:
        raise ValueError("completed_at moments must be timezone-aware")
    return moment.astimezone(datetime.UTC).strftime(_UTC_FORMAT)


def completed_after(now: datetime.datetime, window: datetime.timedelta) -> str:
    """The ``completed_at`` text ``window`` before ``now``: a contest stamped after it finished inside the window."""
    return format_utc(now - window)


def completion_cutoff(now: datetime.datetime) -> str:
    """The ``completed_at`` text at ``now``'s window edge: a contest stamped after it is inside the window."""
    return completed_after(now, COMPLETION_WINDOW)


def completed_primary_contest_ids(conn: sqlite3.Connection, sport: type[Sport], cutoff: str) -> list[int]:
    """The primary contest of each start day of a sport, when it is ``COMPLETED`` after ``cutoff``, newest first.

    ``cutoff`` is a ``completed_after()`` text. The primary contest is the one
    ``ContestDatabase.get_recently_completed_contest`` prefers (followed VIP contests first), chosen
    among the day's contests of every draft group and status but ``CANCELLED``: while the day's
    preferred contest is unfinished, no lower one stands in for it. Cancelled contests and those with
    no stamp never match.
    """
    try:
        followed = followed_completed_first(conn)
        sql = (
            "SELECT dk_id FROM ("
            "  SELECT dk_id, status, completed_at, ROW_NUMBER() OVER ("
            "    PARTITION BY substr(start_date, 1, 10) "
            f"    ORDER BY {followed}(entry_fee >= ?) DESC, entry_fee DESC, entries DESC, start_date DESC, dk_id DESC"
            "  ) AS pick "
            "  FROM contests "
            "  WHERE sport=? AND name LIKE ? AND status IS NOT ?"
            ") WHERE pick=1 AND status=? AND completed_at IS NOT NULL AND completed_at > ? "
            "ORDER BY completed_at DESC, dk_id DESC"
        )
        args = (sport.sheet_min_entry_fee, sport.name, sport.keyword, CANCELLED_STATUS, COMPLETED_STATUS, cutoff)
        cur = conn.execute(sql, args)
        return [int(row[0]) for row in cur.fetchall()]
    except sqlite3.Error:
        logger.exception("sqlite error in completed_primary_contest_ids()")
        return []


def completed_between(conn: sqlite3.Connection, first: datetime.date, last: datetime.date) -> list[tuple]:
    """Every ``COMPLETED`` contest that started on ``first`` through ``last``, earliest first.

    Rows are ``(dk_id, sport, name, start_date, positions_paid, entry_fee, total_prizes)``.
    Raises ``sqlite3.Error``: an empty list would read as a week with no contests.
    """
    sql = (
        "SELECT dk_id, sport, name, start_date, positions_paid, entry_fee, total_prizes FROM contests "
        "WHERE status=? AND substr(start_date, 1, 10) BETWEEN ? AND ? ORDER BY start_date, dk_id"
    )
    return conn.execute(sql, (COMPLETED_STATUS, first.isoformat(), last.isoformat())).fetchall()
