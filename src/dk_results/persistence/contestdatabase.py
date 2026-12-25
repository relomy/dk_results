import datetime
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from dk_results import clock
from dk_results.domain.contest import Contest
from dk_results.persistence.sqlite_guard import _sqlite_guard

COMPLETED_STATUS = "COMPLETED"
CANCELLED_STATUS = "CANCELLED"

# How long after its completed-at a COMPLETED contest stays in the snapshot
# feed for a sport with no live contest (ADR-0015).
COMPLETION_WINDOW = datetime.timedelta(hours=18)

_UTC_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _format_utc(moment: datetime.datetime) -> str:
    """Render a tz-aware moment as the fixed-width UTC text used for ``completed_at``.

    Raises ``ValueError`` for a naive moment: ``astimezone()`` would silently read it as
    host-local time and shift both the stamp and the window cutoff by the UTC offset.
    """
    if moment.tzinfo is None:
        raise ValueError("completed_at moments must be timezone-aware")
    return moment.astimezone(datetime.UTC).strftime(_UTC_FORMAT)


def completed_after(now: datetime.datetime, window: datetime.timedelta) -> str:
    """The ``completed_at`` text ``window`` before ``now``: a contest stamped after it finished inside the window."""
    return _format_utc(now - window)


def completion_cutoff(now: datetime.datetime) -> str:
    """The ``completed_at`` text at ``now``'s window edge: a contest stamped after it is inside the window."""
    return completed_after(now, COMPLETION_WINDOW)


@dataclass(frozen=True)
class ContestRow:
    """A single contest read by ID, complete whatever its source (ADR-0006).

    :meth:`ContestDatabase.get_contest_by_id` fills every field from the ``contests``
    row, in that query's ``SELECT`` order; the snapshot collector's DraftKings-detail
    constructor fills the same fields from a contest detail, which has no
    ``completed_at``. Field values are the heterogeneous scalars SQLite and the DK
    payload return, so they stay ``Any``.
    """

    dk_id: Any
    name: Any
    draft_group: Any
    positions_paid: Any
    start_date: Any
    entry_fee: Any
    entries: Any
    contest_state: Any = None
    contest_completed: Any = None
    prize_pool: Any = None
    max_entries_per_user: Any = None
    completed_at: str | None = None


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


@dataclass(frozen=True)
class VipCashStatus:
    """One tracked VIP's standings row in one contest (ADR-0011).

    Published with its poll via :meth:`ContestDatabase.persist_standings_cash_snapshot`
    and read with the cash line via :meth:`ContestDatabase.get_standings_cash_snapshot`
    (ADR-0011), following the named-shape precedent set by :class:`ContestRow` (ADR-0006).
    """

    vip_name: Any
    rank: Any
    points: Any


@dataclass(frozen=True)
class StandingsCashSnapshot:
    """The persisted cash line and VIP rows from one standings poll (ADR-0011)."""

    cash_line: tuple[int | None, float | None]
    vip_statuses: list[VipCashStatus]


class ContestDatabase:
    def __init__(self, sqlite3_database: str, logger: logging.Logger | None = None) -> None:
        """
        Initialize ContestDatabase with SQLite database file.

        Args:
            sqlite3_database (str): Path to SQLite database file.
            logger (logging.Logger, optional): Logger instance.
        """
        self.logger = logger or logging.getLogger(__name__)
        self.sqlite_path = sqlite3_database
        self.conn: sqlite3.Connection = sqlite3.connect(sqlite3_database)

    @classmethod
    def from_connection(cls, conn: sqlite3.Connection, logger: logging.Logger | None = None) -> "ContestDatabase":
        """
        Wrap an existing SQLite connection instead of opening a new one.

        The caller retains ownership of the connection; ``close()`` will close
        the shared connection, so only call it when you own the connection.

        Args:
            conn (sqlite3.Connection): An already-open SQLite connection.
            logger (logging.Logger, optional): Logger instance.

        Returns:
            ContestDatabase: Instance backed by the given connection.
        """
        instance = cls.__new__(cls)
        instance.logger = logger or logging.getLogger(__name__)
        instance.sqlite_path = "<connection>"
        instance.conn = conn
        return instance

    def ensure_schema(self) -> None:
        """
        Create the contests/vip_cash_status tables if they do not exist, and
        bring an already-existing database up to date with any columns added
        since (the guarded cash-line migration, ADR-0011).
        """
        sql = """
        CREATE TABLE IF NOT EXISTS "contests" (
            "dk_id" INTEGER PRIMARY KEY,
            "sport" varchar(10) NOT NULL,
            "name"  varchar(50) NOT NULL,
            "start_date"    datetime NOT NULL,
            "draft_group"   INTEGER NOT NULL,
            "total_prizes"  INTEGER NOT NULL,
            "entries"       INTEGER NOT NULL,
            "positions_paid"        INTEGER,
            "entry_fee"     INTEGER NOT NULL,
            "entry_count"   INTEGER NOT NULL,
            "max_entry_count"       INTEGER NOT NULL,
            "completed"     INTEGER NOT NULL DEFAULT 0,
            "status"        TEXT,
            "completed_at"  TEXT
        );
        """
        self.conn.execute(sql)
        self._migrate_cash_line_columns()
        self._create_vip_cash_status_table()
        self.conn.commit()

    def _migrate_cash_line_columns(self) -> None:
        """
        Add the cash-line columns (ADR-0011) to an existing ``contests``
        table if they aren't already present. ``ensure_schema``'s
        ``CREATE TABLE IF NOT EXISTS`` only shapes a brand-new table, so an
        already-deployed database file needs this guarded ``ALTER TABLE``
        to pick up columns added after it was first created.
        """
        cur = self.conn.cursor()
        cur.execute('PRAGMA table_info("contests")')
        existing_columns = {row[1] for row in cur.fetchall()}
        if "cash_line_rank" not in existing_columns:
            cur.execute('ALTER TABLE "contests" ADD COLUMN "cash_line_rank" INTEGER')
        if "cash_line_points" not in existing_columns:
            cur.execute('ALTER TABLE "contests" ADD COLUMN "cash_line_points" REAL')
        if "completed_at" not in existing_columns:
            cur.execute('ALTER TABLE "contests" ADD COLUMN "completed_at" TEXT')

    def _create_vip_cash_status_table(self) -> None:
        """Create the vip_cash_status table if it does not exist."""
        sql = """
        CREATE TABLE IF NOT EXISTS "vip_cash_status" (
            "dk_id" INTEGER NOT NULL,
            "vip_name" TEXT NOT NULL,
            "rank" INTEGER,
            "points" REAL,
            PRIMARY KEY ("dk_id", "vip_name")
        );
        """
        self.conn.execute(sql)

    def compare_contests(self, contests: list[Contest]) -> list[int]:
        """
        Compare given contests with those in the database and return new contest IDs.

        Args:
            contests (list[Contest]): List of Contest objects.

        Returns:
            list[int]: List of new contest IDs not found in the database.
        """
        dk_ids = [c.id for c in contests]
        if not dk_ids:
            return []
        sql = "SELECT dk_id FROM contests WHERE dk_id IN ({})".format(", ".join("?" for _ in dk_ids))
        cur = self.conn.cursor()
        cur.execute(sql, dk_ids)
        rows = cur.fetchall()
        found_ids = {row[0] for row in rows}
        return [dk_id for dk_id in dk_ids if dk_id not in found_ids]

    def get_stored_draft_groups(self, sport: str) -> set[int]:
        """Return the draft groups with a stored contest for ``sport``."""
        return {row[0] for row in self.conn.execute("SELECT draft_group FROM contests WHERE sport=?", (sport,))}

    def insert_contests(self, contests: list[Contest]) -> None:
        """
        Insert contests into the database, ignoring duplicates.

        Args:
            contests (list[Contest]): List of Contest objects.
        """
        columns = [
            "sport",
            "dk_id",
            "name",
            "start_date",
            "draft_group",
            "total_prizes",
            "entries",
            "entry_fee",
            "entry_count",
            "max_entry_count",
        ]
        sql = "INSERT OR IGNORE INTO contests ({}) VALUES ({});".format(
            ", ".join(columns), ", ".join("?" for _ in columns)
        )
        cur = self.conn.cursor()
        for contest in contests:
            tpl_contest = (
                contest.sport,
                contest.id,
                contest.name,
                contest.start_dt.isoformat(sep=" "),
                contest.draft_group,
                contest.total_prizes,
                contest.entries,
                contest.entry_fee,
                contest.entry_count,
                contest.max_entry_count,
            )
            cur.execute(sql, tpl_contest)
        self.conn.commit()

    def close(self) -> None:
        """
        Close the database connection.
        """
        self.conn.close()

    def sync_draft_group_start_dates(self, draft_group_start_dates: dict[int, datetime.datetime]) -> int:
        """
        Update start_date for contests in draft groups when the start time changes.

        Args:
            draft_group_start_dates (dict[int, datetime.datetime]): Draft group IDs
                mapped to their latest start datetime (naive, seconds precision).

        Returns:
            int: Number of draft groups updated (not rows updated).
        """
        if not draft_group_start_dates:
            return 0

        draft_group_ids = sorted(draft_group_start_dates.keys())
        cur = self.conn.cursor()
        sql = "SELECT draft_group, start_date FROM contests WHERE draft_group IN ({})".format(
            ", ".join("?" for _ in draft_group_ids)
        )
        cur.execute(sql, draft_group_ids)
        rows = cur.fetchall()
        if not rows:
            return 0

        groups_to_update: dict[int, str] = {}
        for draft_group, start_date in rows:
            new_dt = draft_group_start_dates.get(draft_group)
            if new_dt is None:
                continue
            new_dt = new_dt.replace(microsecond=0)
            try:
                existing_dt = datetime.datetime.fromisoformat(str(start_date)).replace(microsecond=0)
            except (TypeError, ValueError):
                existing_dt = None
            if existing_dt != new_dt:
                groups_to_update[draft_group] = new_dt.isoformat(sep=" ")

        updates = 0
        for draft_group, new_dt_str in groups_to_update.items():
            cur.execute(
                "UPDATE contests SET start_date=? WHERE draft_group=? AND start_date!=?",
                (new_dt_str, draft_group, new_dt_str),
            )
            if cur.rowcount:
                updates += 1
        self.conn.commit()
        return updates

    def get_live_contest(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> tuple | None:
        """
        Get a live contest matching the criteria. Prefer contests at or above the
        minimum entry fee; if none exist, fall back to the highest entry fee
        below the minimum.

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
        for up to ``limit`` live contests in selection order.
        """
        cur = self.conn.cursor()
        cur.execute(
            f"SELECT {columns}, CASE WHEN entry_fee >= ? THEN 0 ELSE 1 END AS selection_priority "
            "FROM contests "
            "WHERE sport=? AND name LIKE ? AND start_date <= ? AND completed=0 "
            "ORDER BY selection_priority ASC, entry_fee DESC, entries DESC, start_date DESC, dk_id DESC LIMIT ?",
            (entry_fee, sport, keyword, clock.local_stamp(now), limit),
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
        ``get_live_contest``. Cancelled contests and contests completed before
        ``completed_at`` existed (NULL) never match.

        Returns:
            tuple | None: (dk_id, name, draft_group, positions_paid, start_date) if found, else None.
        """
        cur = self.conn.cursor()
        try:
            cutoff = completion_cutoff(now)
            base_sql = (
                "SELECT dk_id, name, draft_group, positions_paid, start_date "
                "FROM contests "
                "WHERE sport=? "
                "  AND name LIKE ? "
                "  AND status=? "
                "  AND completed_at IS NOT NULL "
                "  AND completed_at > ? "
            )
            ordering = " ORDER BY entry_fee DESC, entries DESC, start_date DESC, dk_id DESC LIMIT 1"
            args = (sport, keyword, COMPLETED_STATUS, cutoff)
            cur.execute(base_sql + "  AND entry_fee >= ?" + ordering, (*args, entry_fee))
            row = cur.fetchone()
            if row:
                return row
            cur.execute(base_sql + "  AND entry_fee < ?" + ordering, (*args, entry_fee))
            return cur.fetchone()
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_recently_completed_contest() (%s)", self.sqlite_path)
            return None

    def get_completed_contest_ids(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, completed_after: str
    ) -> list[int]:
        """
        The primary contest of each start day of a sport, when it is ``COMPLETED`` and its ``completed_at`` is
        after ``completed_after`` (a ``completed_after()`` text), newest first. The primary contest is the one
        ``get_recently_completed_contest`` prefers, chosen among the day's contests of every draft group and
        status but ``CANCELLED``: while the day's preferred contest is unfinished, no lower one stands in for it.
        Cancelled contests and those with no stamp never match.
        """
        sql = (
            "SELECT dk_id FROM ("
            "  SELECT dk_id, status, completed_at, ROW_NUMBER() OVER ("
            "    PARTITION BY substr(start_date, 1, 10) "
            "    ORDER BY (entry_fee >= ?) DESC, entry_fee DESC, entries DESC, start_date DESC, dk_id DESC"
            "  ) AS pick "
            "  FROM contests "
            "  WHERE sport=? AND name LIKE ? AND status IS NOT ?"
            ") WHERE pick=1 AND status=? AND completed_at IS NOT NULL AND completed_at > ? "
            "ORDER BY completed_at DESC, dk_id DESC"
        )
        try:
            cur = self.conn.execute(
                sql, (entry_fee, sport, keyword, CANCELLED_STATUS, COMPLETED_STATUS, completed_after)
            )
            return [int(row[0]) for row in cur.fetchall()]
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_completed_contest_ids() (%s)", self.sqlite_path)
            return []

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

    def get_incomplete_contests(self, *, now: datetime.datetime) -> list[tuple] | None:
        """
        Get contests that have started but are not yet complete.

        A contest counts as incomplete when its start time has passed and either
        positions_paid is still NULL or completed is 0.

        Returns:
            list[tuple] | None: Each tuple is
                (dk_id, draft_group, entries, positions_paid, status, completed,
                name, start_date, sport). None on SQLite error.
        """
        try:
            cur = self.conn.cursor()
            sql = (
                "SELECT dk_id, draft_group, entries, positions_paid, status, completed, name, start_date, sport "
                "FROM contests "
                "WHERE start_date <= ? "
                "  AND (positions_paid IS NULL OR completed = 0)"
            )
            cur.execute(sql, (clock.local_stamp(now),))
            return cur.fetchall()
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_incomplete_contests()")
            return None

    def update_contest(
        self,
        dk_id: int,
        *,
        positions_paid: int | None,
        status: str | None,
        completed: int,
        now: datetime.datetime,
    ) -> None:
        """
        Update the mutable state fields for a single contest.

        The first time the status is ``COMPLETED`` the contest is stamped with
        ``completed_at`` (UTC, ``now``); the stamp never changes afterwards.
        ``CANCELLED`` and other statuses are never stamped.

        Args:
            dk_id (int): Contest to update.
            positions_paid (int | None): Number of paid positions.
            status (str | None): Contest status string.
            completed (int): Completion flag (0 or 1).
            now (datetime): Tz-aware observation time used for the ``completed_at`` stamp.
        """
        cur = self.conn.cursor()
        sql = (
            "UPDATE contests SET positions_paid=?, status=?, completed=?, "
            "completed_at=CASE WHEN ?=1 THEN COALESCE(completed_at, ?) ELSE completed_at END "
            "WHERE dk_id=?"
        )
        stamp = _format_utc(now)
        try:
            cur.execute(sql, (positions_paid, status, completed, int(status == COMPLETED_STATUS), stamp, dk_id))
            self.conn.commit()
            self.logger.info(
                "contest_update contest_id=%s positions_paid=%s status=%r completed=%s rows=%d",
                dk_id,
                positions_paid,
                status,
                completed,
                cur.rowcount,
            )
        except sqlite3.Error:
            self.logger.exception("sqlite error in update_contest()")

    def get_contest_by_id(self, dk_id: int) -> ContestRow | None:
        """
        Get one contest by dk_id, with its state, completion, prize pool, per-user
        entry limit and ``completed_at`` stamp.

        Returns:
            ContestRow | None: the full contest row, or None if absent / on SQLite error.
        """
        cur = self.conn.cursor()
        try:
            sql = (
                "SELECT dk_id, name, draft_group, positions_paid, start_date, entry_fee, entries, "
                "       status, completed, total_prizes, max_entry_count, completed_at "
                "FROM contests "
                "WHERE dk_id=? "
                "LIMIT 1"
            )
            cur.execute(sql, (dk_id,))
            row = cur.fetchone()
            return ContestRow(*row) if row is not None else None
        except sqlite3.Error:
            self.logger.exception("sqlite error in get_contest_by_id()")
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

    @_sqlite_guard(rollback=True)
    def persist_standings_cash_snapshot(
        self, dk_id: int, rank: int | None, points: float | None, statuses: list[VipCashStatus]
    ) -> None:
        """Publish one complete standings poll atomically, including an empty VIP set."""
        cur = self.conn.cursor()
        cur.execute(
            'UPDATE "contests" SET "cash_line_rank"=?, "cash_line_points"=? WHERE "dk_id"=?', (rank, points, dk_id)
        )
        cur.execute('DELETE FROM "vip_cash_status" WHERE "dk_id"=?', (dk_id,))
        cur.executemany(
            'INSERT INTO "vip_cash_status" ("dk_id", "vip_name", "rank", "points") VALUES (?, ?, ?, ?)',
            [(dk_id, status.vip_name, status.rank, status.points) for status in statuses],
        )
        self.conn.commit()

    @_sqlite_guard()
    def get_standings_cash_snapshot(self, dk_id: int) -> StandingsCashSnapshot | None:
        """Read the cash line and VIP rows in one SQLite statement snapshot."""
        cur = self.conn.cursor()
        cur.execute(
            'SELECT c."cash_line_rank", c."cash_line_points", v."vip_name", v."rank", v."points" '
            'FROM "contests" AS c LEFT JOIN "vip_cash_status" AS v ON v."dk_id"=c."dk_id" '
            'WHERE c."dk_id"=? ORDER BY v."vip_name"',
            (dk_id,),
        )
        rows = cur.fetchall()
        if not rows:
            return None
        first = rows[0]
        statuses = [VipCashStatus(vip_name=row[2], rank=row[3], points=row[4]) for row in rows if row[2] is not None]
        return StandingsCashSnapshot(cash_line=(first[0], first[1]), vip_statuses=statuses)
