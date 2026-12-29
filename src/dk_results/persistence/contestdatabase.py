import datetime
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from dk_results import clock
from dk_results.domain.contest import Contest
from dk_results.persistence.completed_contests import (
    COMPLETED_STATUS,
    COMPLETION_WINDOW,
    completion_cutoff,
    format_utc,
)
from dk_results.persistence.contest_selection_reads import ContestSelectionReads, LiveContestCandidate
from dk_results.persistence.sqlite_guard import _sqlite_guard
from dk_results.persistence.vip_follow import follow_upcoming, followed_upcoming

__all__ = [
    "COMPLETION_WINDOW",
    "ContestDatabase",
    "ContestRow",
    "LiveContestCandidate",
    "StandingsCashSnapshot",
    "VipCashStatus",
    "completion_cutoff",
]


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
    """The SQLite boundary for contest rows: schema, writes, reads and standings cash snapshots.

    The reads that pick contests (live, upcoming, recently completed) are forwarded
    to a :class:`ContestSelectionReads` collaborator that shares this connection.
    """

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
        self._selection = self._build_selection_reads()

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
        instance._selection = instance._build_selection_reads()
        return instance

    def _build_selection_reads(self) -> ContestSelectionReads:
        return ContestSelectionReads(lambda: self.conn, lambda: self.logger, lambda: self.sqlite_path)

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
            "completed_at"  TEXT,
            "vip_followed"  INTEGER NOT NULL DEFAULT 0
        );
        """
        self.conn.execute(sql)
        self._migrate_added_columns()
        self._create_vip_cash_status_table()
        self.conn.commit()

    def _migrate_added_columns(self) -> None:
        """
        Add the columns newer than an existing ``contests`` table, which
        ``CREATE TABLE IF NOT EXISTS`` leaves alone.
        """
        cur = self.conn.cursor()
        cur.execute('PRAGMA table_info("contests")')
        existing_columns = {row[1] for row in cur.fetchall()}
        added = {
            "cash_line_rank": "INTEGER",
            "cash_line_points": "REAL",
            "completed_at": "TEXT",
            "vip_followed": "INTEGER NOT NULL DEFAULT 0",
        }
        for column, definition in added.items():
            if column not in existing_columns:
                cur.execute(f'ALTER TABLE "contests" ADD COLUMN "{column}" {definition}')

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
        The live contest for a sport, preferring ``entry_fee`` or more, as
        (dk_id, name, draft_group, positions_paid, start_date); None if none or on SQLite error.
        """
        return self._selection.get_live_contest(sport, entry_fee, keyword, now=now)

    def get_live_contests(
        self, sports: list[str] | None = None, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> list[tuple]:
        """
        One live contest per sport (all sports if ``sports`` is None), as
        (dk_id, name, draft_group, positions_paid, start_date, sport); empty on SQLite error.
        """
        return self._selection.get_live_contests(sports, entry_fee, keyword, now=now)

    def follow_upcoming_contest(self, sport: str, dk_id: int | None, *, now: datetime.datetime) -> None:
        """Make ``dk_id`` the sport's one followed contest still to start; ``None`` follows none."""
        follow_upcoming(self.conn, sport, dk_id, now)

    def get_followed_upcoming_contest(self, sport: str, *, now: datetime.datetime) -> tuple | None:
        """The followed contest still to start, as (dk_id, name, draft_group, positions_paid, start_date)."""
        return followed_upcoming(self.conn, sport, now)

    def get_recently_completed_contest(
        self,
        sport: str,
        entry_fee: int = 25,
        keyword: str = "%",
        *,
        now: datetime.datetime,
    ) -> tuple | None:
        """
        The primary ``COMPLETED`` contest inside the completion window, as
        (dk_id, name, draft_group, positions_paid, start_date); None if none or on SQLite error.
        """
        return self._selection.get_recently_completed_contest(sport, entry_fee, keyword, now=now)

    def get_next_upcoming_contest(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> tuple | None:
        """
        The next contest to start with at least ``entry_fee``, as
        (dk_id, name, draft_group, positions_paid, start_date); None if none or on SQLite error.
        """
        return self._selection.get_next_upcoming_contest(sport, entry_fee, keyword, now=now)

    def get_todays_upcoming_contests(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", *, now: datetime.datetime
    ) -> list[tuple] | None:
        """Today's (Eastern) contests still to start, in selection order; ``None`` on SQLite error."""
        return self._selection.get_todays_upcoming_contests(sport, entry_fee, keyword, now=now)

    def meets_criteria(self, dk_id: int, entry_fee: int = 25, keyword: str = "%") -> bool:
        """Whether the contest has the minimum ``entry_fee`` and a name matching ``keyword``."""
        return self._selection.meets_criteria(dk_id, entry_fee, keyword)

    def get_next_upcoming_contest_any(self, sport: str, *, now: datetime.datetime) -> tuple | None:
        """
        The next contest to start at any entry fee, as
        (dk_id, name, draft_group, positions_paid, start_date); None if none or on SQLite error.
        """
        return self._selection.get_next_upcoming_contest_any(sport, now=now)

    def get_live_contest_candidates(
        self, sport: str, entry_fee: int = 25, keyword: str = "%", limit: int = 5, *, now: datetime.datetime
    ) -> list[LiveContestCandidate]:
        """
        Up to ``limit`` live contests in selection order, the first being
        ``get_live_contest``'s; empty when none match or on SQLite error.
        """
        return self._selection.get_live_contest_candidates(sport, entry_fee, keyword, limit, now=now)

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
        stamp = format_utc(now)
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
