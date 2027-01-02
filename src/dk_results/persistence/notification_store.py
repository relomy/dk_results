"""Persistence for contest-notification idempotency and VIP-presence caching.

`NotificationStore` is the single writer of the ``contest_notifications``,
``contest_vip_presence``, ``contest_vip_scans``, ``contest_soft_finish_messages`` and
``contest_end_pending`` tables. It keeps a milestone from being announced twice, caches
VIP-presence verdicts, saves the VIP names read for a contest,
remembers each contest's latest results message and which "Contest ended"
announcements are still to send. It shares one sqlite file with
``ContestDatabase`` but owns a disjoint set of tables (see ADR 0002).
"""

from __future__ import annotations

import datetime
import json
import logging
import sqlite3
from dataclasses import dataclass

from dk_results import clock

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PendingContestEnd:
    """A contest seen as ended whose "Contest ended" announcement is not yet sent."""

    dk_id: int
    first_seen_at: datetime.datetime
    name: str
    start_date: str
    sport_name: str


@dataclass(frozen=True)
class ResultsMessage:
    """A contest's latest results message: a soft-finish send, or the "ended" results that replaced it.

    ``message_id`` is ``None`` when it cannot be edited or deleted.
    """

    message_id: str | None
    event_key: str
    content: str


@dataclass(frozen=True)
class VipScan:
    """The VIP names saved for one contest (naive local times).

    ``scanned_at`` is when ``names`` were read, ``None`` when no read has named or ruled out anybody.
    ``attempted_at`` is the last read, successful or not. ``complete`` is false when ``names`` may
    be only some of the VIPs entered.
    """

    names: tuple[str, ...]
    complete: bool
    pages: int
    scanned_at: datetime.datetime | None
    attempted_at: datetime.datetime


class NotificationStore:
    """Announcement bookkeeping and VIP-presence cache over a sqlite connection."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._create_tables()

    def _create_tables(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contest_notifications (
                dk_id INTEGER NOT NULL,
                event TEXT NOT NULL,
                announced_at datetime NOT NULL DEFAULT (datetime('now', 'localtime')),
                PRIMARY KEY (dk_id, event)
            );
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contest_vip_presence (
                dk_id INTEGER PRIMARY KEY,
                status TEXT NOT NULL,
                checked_at datetime NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contest_vip_scans (
                dk_id INTEGER PRIMARY KEY,
                vip_names TEXT NOT NULL,
                complete INTEGER NOT NULL,
                pages INTEGER NOT NULL,
                scanned_at TEXT,
                attempted_at TEXT NOT NULL
            );
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contest_soft_finish_messages (
                dk_id INTEGER PRIMARY KEY,
                message_id TEXT,
                event_key TEXT NOT NULL,
                content TEXT NOT NULL
            );
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS contest_end_pending (
                dk_id INTEGER PRIMARY KEY,
                first_seen_at TEXT NOT NULL,
                name TEXT NOT NULL,
                start_date TEXT NOT NULL,
                sport_name TEXT NOT NULL
            );
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS weekly_recaps (
                week_ending TEXT PRIMARY KEY,
                sent_at TEXT NOT NULL
            );
            """
        )
        self._conn.commit()

    # ── Weekly recap ───────────────────────────────────────────────────────────

    def has_weekly_recap(self, week_ending: str) -> bool:
        """Whether the recap of the week ending ``week_ending`` (ISO date) was sent."""
        cur = self._conn.execute("SELECT 1 FROM weekly_recaps WHERE week_ending=?", (week_ending,))
        return cur.fetchone() is not None

    def record_weekly_recap(self, week_ending: str, now: datetime.datetime) -> None:
        """Record that the week's recap was delivered."""
        self._conn.execute(
            "INSERT OR IGNORE INTO weekly_recaps (week_ending, sent_at) VALUES (?, ?)",
            (week_ending, clock.local_stamp(now)),
        )
        self._conn.commit()

    # ── Notification bookkeeping ───────────────────────────────────────────────

    def has_notification(self, dk_id: int, event: str) -> bool:
        """Whether ``event`` has already been announced for ``dk_id``."""
        cur = self._conn.execute(
            "SELECT 1 FROM contest_notifications WHERE dk_id=? AND event=? LIMIT 1",
            (dk_id, event),
        )
        return cur.fetchone() is not None

    def has_any_soft_finish_notification(self, dk_id: int) -> bool:
        """Whether any soft-finish event has been announced for ``dk_id``."""
        cur = self._conn.execute(
            "SELECT 1 FROM contest_notifications WHERE dk_id=? AND event LIKE 'soft_finish:%' LIMIT 1",
            (dk_id,),
        )
        return cur.fetchone() is not None

    def first_results_since(self, since: datetime.datetime) -> list[tuple[int, datetime.datetime]]:
        """(dk_id, time) of each contest whose first soft-finish results message was sent at or after ``since``.

        Oldest first; times are tz-aware.
        """
        cur = self._conn.execute(
            "SELECT dk_id, MIN(announced_at) AS first FROM contest_notifications WHERE event LIKE 'soft_finish:%' "
            "GROUP BY dk_id HAVING first >= ? ORDER BY first, dk_id",
            (clock.local_stamp(since),),
        )
        # Stored as naive local time.
        return [(dk_id, datetime.datetime.fromisoformat(first).astimezone()) for dk_id, first in cur.fetchall()]

    def record_notification(self, dk_id: int, event: str, now: datetime.datetime) -> None:
        """Record that ``event`` was announced for ``dk_id`` (idempotent)."""
        try:
            self._conn.execute(
                "INSERT OR IGNORE INTO contest_notifications (dk_id, event, announced_at) VALUES (?, ?, ?)",
                (dk_id, event, clock.local_stamp(now)),
            )
            self._conn.commit()
        except (sqlite3.Error, AttributeError):
            logger.exception("sqlite error inserting notification")

    # ── Contest-end announcements still to send ────────────────────────────────

    def mark_end_pending(self, pending: PendingContestEnd) -> None:
        """Remember that ``pending``'s announcement is due; the first sighting's time is kept."""
        try:
            self._conn.execute(
                "INSERT OR IGNORE INTO contest_end_pending (dk_id, first_seen_at, name, start_date, sport_name) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    pending.dk_id,
                    pending.first_seen_at.isoformat(),
                    pending.name,
                    pending.start_date,
                    pending.sport_name,
                ),
            )
            self._conn.commit()
        except sqlite3.Error:
            logger.exception("sqlite error marking contest end pending")

    def clear_end_pending(self, dk_id: int) -> None:
        """Forget ``dk_id``'s pending announcement (sent, skipped on purpose or given up)."""
        try:
            self._conn.execute("DELETE FROM contest_end_pending WHERE dk_id=?", (dk_id,))
            self._conn.commit()
        except sqlite3.Error:
            logger.exception("sqlite error clearing contest end pending")

    def get_end_pending(self) -> list[PendingContestEnd]:
        """Every contest whose "Contest ended" announcement is still to send; unreadable rows are skipped."""
        try:
            rows = self._conn.execute(
                "SELECT dk_id, first_seen_at, name, start_date, sport_name FROM contest_end_pending ORDER BY dk_id"
            ).fetchall()
        except sqlite3.Error:
            logger.exception("sqlite error reading contest end pending")
            return []
        pending = []
        for dk_id, first_seen, name, start_date, sport_name in rows:
            try:
                first_seen_at = datetime.datetime.fromisoformat(first_seen)
            except ValueError:
                logger.exception("skipping contest end pending dk_id=%s; unreadable first_seen_at", dk_id)
                continue
            pending.append(PendingContestEnd(dk_id, first_seen_at, name, start_date, sport_name))
        return pending

    # ── Latest results message ─────────────────────────────────────────────────

    def save_results_message(self, dk_id: int, message: ResultsMessage) -> bool:
        """Replace ``dk_id``'s latest results message; ``False`` when it could not be saved."""
        try:
            self._conn.execute(
                "INSERT OR REPLACE INTO contest_soft_finish_messages (dk_id, message_id, event_key, content) "
                "VALUES (?, ?, ?, ?)",
                (dk_id, message.message_id, message.event_key, message.content),
            )
            self._conn.commit()
        except sqlite3.Error:
            logger.exception("sqlite error saving results message for dk_id=%s", dk_id)
            return False
        return True

    def get_results_message(self, dk_id: int) -> ResultsMessage | None:
        """``dk_id``'s latest results message, or ``None``."""
        cur = self._conn.execute(
            "SELECT message_id, event_key, content FROM contest_soft_finish_messages WHERE dk_id=?",
            (dk_id,),
        )
        row = cur.fetchone()
        return None if row is None else ResultsMessage(*row)

    # ── Saved VIP names ────────────────────────────────────────────────────────

    def get_vip_scan(self, dk_id: int) -> VipScan | None:
        """``dk_id``'s saved VIP names, or ``None`` when it was never read."""
        row = self._conn.execute(
            "SELECT vip_names, complete, pages, scanned_at, attempted_at FROM contest_vip_scans WHERE dk_id=?",
            (dk_id,),
        ).fetchone()
        if row is None:
            return None
        names, complete, pages, scanned_at, attempted_at = row
        return VipScan(
            names=tuple(json.loads(names)),
            complete=bool(complete),
            pages=pages,
            scanned_at=datetime.datetime.fromisoformat(scanned_at) if scanned_at else None,
            attempted_at=datetime.datetime.fromisoformat(attempted_at),
        )

    def save_vip_scan(self, dk_id: int, scan: VipScan) -> None:
        """Replace ``dk_id``'s saved VIP names."""
        self._conn.execute(
            "INSERT OR REPLACE INTO contest_vip_scans "
            "(dk_id, vip_names, complete, pages, scanned_at, attempted_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                dk_id,
                json.dumps(scan.names),
                int(scan.complete),
                scan.pages,
                scan.scanned_at.isoformat(sep=" ") if scan.scanned_at else None,
                scan.attempted_at.isoformat(sep=" "),
            ),
        )
        self._conn.commit()

    # ── VIP-presence cache ─────────────────────────────────────────────────────

    def get_presence(self, dk_id: int) -> tuple[str, str] | None:
        """Return the cached ``(status, checked_at)`` for ``dk_id``, or ``None``."""
        cur = self._conn.execute(
            "SELECT status, checked_at FROM contest_vip_presence WHERE dk_id=? LIMIT 1",
            (dk_id,),
        )
        return cur.fetchone()

    def upsert_presence(self, dk_id: int, status: str, now: datetime.datetime) -> None:
        """Insert or replace the cached presence ``status`` for ``dk_id``."""
        self._conn.execute(
            """
            INSERT INTO contest_vip_presence (dk_id, status, checked_at)
            VALUES (?, ?, ?)
            ON CONFLICT(dk_id) DO UPDATE SET
                status=excluded.status,
                checked_at=excluded.checked_at
            """,
            (dk_id, status, clock.local_stamp(now)),
        )
        self._conn.commit()
