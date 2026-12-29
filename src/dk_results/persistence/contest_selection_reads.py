"""The reads that pick contests (live, upcoming, recently completed), a collaborator of ``ContestDatabase``."""

import datetime
import logging
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from dk_results import clock
from dk_results.domain.sport import Sport, get_sport
from dk_results.persistence.completed_contests import COMPLETED_STATUS, completion_cutoff
from dk_results.persistence.notification_store import dk_ids_with_saved_vips

_EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class LiveContestCandidate:
    """One live contest from :meth:`ContestDatabase.get_live_contest_candidates`, in selection order.

    ``selection_priority`` is 0 at or above the minimum entry fee, else 1.
    """

    dk_id: Any
    name: Any
    entry_fee: Any
    start_date: Any
    entries: Any
    selection_priority: int


def _started(stamp: str) -> datetime.datetime | None:
    """A stored (naive system-local) start time, or ``None`` when it cannot be read."""
    try:
        return datetime.datetime.fromisoformat(str(stamp)).astimezone()
    except ValueError:
        return None


def _vip_pick(conn: sqlite3.Connection, ordered: list[tuple], sport: str) -> int | None:
    """The contest a saved VIP moves to the front of ``ordered`` (dk_id, start_date), if any.

    The first with a VIP among those that started less than the sport's ``live_vip_span`` before
    the newest of ``ordered``, so a VIP in a contest left over from earlier never displaces a
    current one. Measured between starts, not from the clock, so the pick moves only when a
    contest starts or leaves the list.
    """
    with_vips = dk_ids_with_saved_vips(conn)
    if not with_vips:
        return None
    started = [(dk_id, start) for dk_id, stamp in ordered if (start := _started(stamp))]
    if not started:
        return None
    newest = max(start for _, start in started)
    span = (get_sport(sport) or Sport).live_vip_span
    return next((dk_id for dk_id, start in started if dk_id in with_vips and newest - start < span), None)


def _completed_pick(conn: sqlite3.Connection, rows: list[tuple], sport: str) -> tuple | None:
    """From (dk_id, start_date, ...) rows in selection order, the one to show, as ``get_live_contest`` returns it."""
    if not rows:
        return None
    vip_pick = _vip_pick(conn, [row[:2] for row in rows], sport)
    dk_id, start_date, name, draft_group, positions_paid = next((row for row in rows if row[0] == vip_pick), rows[0])
    return dk_id, name, draft_group, positions_paid, start_date


class ContestSelectionReads:
    """The queries that pick contests, for :class:`ContestDatabase`.

    The owner keeps the connection, logger and database path. Each arrives as a
    callable and is read on every use, so reassigning it on the owner takes effect here.
    """

    def __init__(
        self,
        connection: Callable[[], sqlite3.Connection],
        logger: Callable[[], logging.Logger],
        sqlite_path: Callable[[], str],
    ) -> None:
        self._connection = connection
        self._logger = logger
        self._sqlite_path = sqlite_path

    @property
    def conn(self) -> sqlite3.Connection:
        return self._connection()

    @property
    def logger(self) -> logging.Logger:
        return self._logger()

    @property
    def sqlite_path(self) -> str:
        return self._sqlite_path()

    def get_live_contest(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> tuple | None:
        """
        Get a live contest matching the criteria. A contest with a saved VIP comes
        first; otherwise prefer contests at or above the minimum entry fee, and if
        none exist, fall back to the highest entry fee below the minimum.

        Args:
            sport (str): Sport name.
            entry_fee (int, optional): Minimum entry fee. Defaults to 25.
            keyword (str, optional): Name keyword pattern. Defaults to "%".

        Returns:
            tuple | None: (dk_id, name, draft_group, positions_paid, start_date) if found, else None.
        """
        try:
            rows = self._select_live(
                "dk_id, name, draft_group, positions_paid, start_date", sport, entry_fee, keyword, 1, now
            )
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_live_contest() (%s)", self.sqlite_path)
            return None
        if not rows:
            return None
        row = rows[0][:-1]
        self.logger.debug(
            "contest_lookup contest_id=%s name=%r draft_group=%s positions_paid=%s start=%r",
            *row,
        )
        return row

    def _select_live(
        self, columns: str, sport: str, entry_fee: int, keyword: str, limit: int, now: datetime.datetime
    ) -> list[tuple]:
        """
        The live-contest selection both live reads share (issue #333): ``columns``
        plus a trailing ``selection_priority`` (0 at or above ``entry_fee``, else 1),
        for up to ``limit`` live contests in selection order. A contest with a saved
        VIP goes first (see ``_vip_pick``).
        """
        where = "FROM contests WHERE sport=? AND name LIKE ? AND start_date <= ? AND completed=0 "
        order = "(entry_fee >= ?) DESC, entry_fee DESC, entries DESC, start_date DESC, dk_id DESC"
        live = (sport, keyword, clock.local_stamp(now))
        cur = self.conn.cursor()
        cur.execute(f"SELECT dk_id, start_date {where}ORDER BY {order}", (*live, entry_fee))
        vip_pick = _vip_pick(self.conn, cur.fetchall(), sport)
        cur.execute(
            f"SELECT {columns}, CASE WHEN entry_fee >= ? THEN 0 ELSE 1 END AS selection_priority "
            f"{where}ORDER BY (dk_id IS ?) DESC, {order} LIMIT ?",
            (entry_fee, *live, vip_pick, entry_fee, limit),
        )
        return cur.fetchall()

    def get_live_contests(
        self, sports: list[str] | None = None, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> list[tuple]:
        """
        Get one live contest per sport, using the same fallback as get_live_contest:
        prefer contests at or above the minimum entry fee; if none exist for a sport,
        fall back to the highest entry fee below the minimum.

        Args:
            sports (list[str] | None): Sport names to include; if None, include all.
            entry_fee (int, optional): Minimum entry fee. Defaults to 25.
            keyword (str, optional): Name keyword pattern. Defaults to "%".

        Returns:
            list[tuple]: Each tuple is (dk_id, name, draft_group, positions_paid, start_date, sport).
        """
        cur = self.conn.cursor()
        try:
            sport_list = list(sports) if sports else []

            if not sport_list:
                cur.execute(
                    """
                    SELECT DISTINCT sport
                    FROM contests
                    WHERE name LIKE ?
                      AND start_date <= ?
                      AND completed=0
                    """,
                    (keyword, clock.local_stamp(now)),
                )
                sport_list = [row[0] for row in cur.fetchall()]

            rows: list[tuple] = []
            for sport_name in sorted(sport_list):
                live = self.get_live_contest(sport_name, entry_fee, keyword, now=now)
                if live:
                    dk_id, name, draft_group, positions_paid, start_date = live
                    rows.append((dk_id, name, draft_group, positions_paid, start_date, sport_name))

            self.logger.debug("returning %d live contests", len(rows))
            return rows
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_live_contests()")
            return []

    def get_recently_completed_contest(
        self,
        sport: str,
        entry_fee: int = 25,
        keyword: str = "%",
        *,
        now: datetime.datetime,
    ) -> tuple | None:
        """
        Get the primary ``COMPLETED`` contest for a sport whose ``completed_at``
        is inside the completion window, using the same preference as
        ``get_live_contest``, saved VIPs included. Cancelled contests and contests completed before
        ``completed_at`` existed (NULL) never match.

        Returns:
            tuple | None: (dk_id, name, draft_group, positions_paid, start_date) if found, else None.
        """
        cur = self.conn.cursor()
        try:
            cur.execute(
                "SELECT dk_id, start_date, name, draft_group, positions_paid FROM contests "
                "WHERE sport=? AND name LIKE ? AND status=? "
                "  AND completed_at IS NOT NULL AND completed_at > ? AND entry_fee IS NOT NULL "
                "ORDER BY (entry_fee >= ?) DESC, entry_fee DESC, entries DESC, start_date DESC, dk_id DESC",
                (sport, keyword, COMPLETED_STATUS, completion_cutoff(now), entry_fee),
            )
            return _completed_pick(self.conn, cur.fetchall(), sport)
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_recently_completed_contest() (%s)", self.sqlite_path)
            return None

    def get_next_upcoming_contest(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> tuple | None:
        """
        Get the next upcoming contest matching the criteria.

        Args:
            sport (str): Sport name.
            entry_fee (int, optional): Minimum entry fee. Defaults to 25.
            keyword (str, optional): Name keyword pattern. Defaults to "%".

        Returns:
            tuple | None: (dk_id, name, draft_group, positions_paid, start_date) if found, else None.
        """
        cur = self.conn.cursor()
        try:
            sql = (
                "SELECT dk_id, name, draft_group, positions_paid, start_date "
                "FROM contests "
                "WHERE sport=? "
                "  AND name LIKE ? "
                "  AND entry_fee >= ? "
                "  AND start_date > ? "
                "  AND completed=0 "
                "ORDER BY start_date ASC, entry_fee DESC, entries DESC "
                "LIMIT 1"
            )
            cur.execute(sql, (sport, keyword, entry_fee, clock.local_stamp(now)))
            row = cur.fetchone()
            return row or None
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_next_upcoming_contest()")
            return None

    def get_todays_upcoming_contests(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> list[tuple] | None:
        """
        The sport's contests still to start today (Eastern), in selection order:
        those meeting ``entry_fee`` and ``keyword`` first, then by start time, fee and size.

        Returns:
            list[tuple] | None: (dk_id, name, draft_group, positions_paid, start_date); ``None`` on SQLite error,
            so a caller can tell it from a day with no contests.
        """
        tomorrow = now.astimezone(_EASTERN).date() + datetime.timedelta(days=1)
        day_end = datetime.datetime.combine(tomorrow, datetime.time(), _EASTERN)
        cur = self.conn.cursor()
        try:
            cur.execute(
                "SELECT dk_id, name, draft_group, positions_paid, start_date FROM contests "
                "WHERE sport=? AND start_date > ? AND start_date < ? AND completed=0 "
                "ORDER BY (entry_fee >= ? AND name LIKE ?) DESC, start_date ASC, "
                "entry_fee DESC, entries DESC, dk_id DESC",
                (sport, clock.local_stamp(now), clock.local_stamp(day_end), entry_fee, keyword),
            )
            return cur.fetchall()
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_todays_upcoming_contests()")
            return None

    def meets_criteria(self, dk_id: int, entry_fee: int = 25, keyword: str = "%") -> bool:
        """Whether the contest has the minimum ``entry_fee`` and a name matching ``keyword``."""
        cur = self.conn.cursor()
        cur.execute(
            "SELECT 1 FROM contests WHERE dk_id=? AND entry_fee >= ? AND name LIKE ?", (dk_id, entry_fee, keyword)
        )
        return cur.fetchone() is not None

    def get_next_upcoming_contest_any(self, sport: str, *, now: datetime.datetime) -> tuple | None:
        """
        Get the next upcoming contest for a sport, regardless of criteria.

        Args:
            sport (str): Sport name.

        Returns:
            tuple | None: (dk_id, name, draft_group, positions_paid, start_date) if found, else None.
        """
        cur = self.conn.cursor()
        try:
            sql = (
                "SELECT dk_id, name, draft_group, positions_paid, start_date "
                "FROM contests "
                "WHERE sport=? "
                "  AND start_date > ? "
                "  AND completed=0 "
                "ORDER BY start_date ASC, entry_fee DESC, entries DESC "
                "LIMIT 1"
            )
            cur.execute(sql, (sport, clock.local_stamp(now)))
            row = cur.fetchone()
            return row or None
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_next_upcoming_contest_any()")
            return None

    def get_live_contest_candidates(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", limit: int = 5, *, now: datetime.datetime
    ) -> list[LiveContestCandidate]:
        """
        Get the top-N live contests in selection order; the first is the one
        ``get_live_contest`` returns.

        Returns:
            list[LiveContestCandidate]: empty when none match or on SQLite error.
        """
        try:
            rows = self._select_live(
                "dk_id, name, entry_fee, start_date, entries", sport, entry_fee, keyword, limit, now
            )
            return [LiveContestCandidate(*row) for row in rows]
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_live_contest_candidates()")
            return []
