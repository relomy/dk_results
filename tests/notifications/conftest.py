import datetime
import sqlite3
import time

import pytest
from persistence.builders import insert_contest

from dk_results.domain.sport import NBASport
from dk_results.notifications.vip_scan import VipScanner
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore
from tests.clock_lock import local_tz


class FakeSender:
    """A MessageSender that records every message it is asked to send."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_message(self, message: str) -> None:
        self.messages.append(message)


@pytest.fixture
def sender() -> FakeSender:
    return FakeSender()


# ── The VIP scan ─────────────────────────────────────────────────────────────


@pytest.fixture
def eastern():
    with local_tz("America/New_York"):
        yield


@pytest.fixture
def db():
    database = ContestDatabase.from_connection(sqlite3.connect(":memory:"))
    database.ensure_schema()
    yield database
    database.close()


@pytest.fixture
def store(db):
    return NotificationStore(db.conn)


@pytest.fixture
def at():
    def moment(hour: int, minute: int = 0) -> datetime.datetime:
        """A moment on 2026-12-27 Eastern (UTC-5)."""
        return datetime.datetime(2026, 12, 27, hour, minute, tzinfo=datetime.timezone(datetime.timedelta(hours=-5)))

    return moment


@pytest.fixture
def add_contest(db):
    def add(dk_id: int, fee: int = 25, start: str = "2026-12-27 19:00:00", **kwargs) -> None:
        insert_contest(db, dk_id=dk_id, entry_fee=fee, start_date=start, status="UPCOMING", **kwargs)

    return add


@pytest.fixture
def scan(db, store):
    def run(entrants, now, *, vips=("VipOne", "VipTwo"), monotonic=time.monotonic) -> None:
        VipScanner(
            contest_db=db,
            results=entrants,
            sport_choices={"NBA": NBASport},
            vips=list(vips),
            now=now,
            monotonic=monotonic,
        ).run(store)

    return run


class _TodayUnreadable:
    """A connection on which only the query for today's contests fails."""

    def __init__(self, conn) -> None:
        self._conn = conn

    def cursor(self):
        return _TodayUnreadableCursor(self._conn.cursor())

    def __getattr__(self, name):
        return getattr(self._conn, name)


class _TodayUnreadableCursor:
    def __init__(self, cursor) -> None:
        self._cursor = cursor

    def execute(self, sql, params=()):
        if "start_date < ?" in sql:
            raise sqlite3.OperationalError("database is locked")
        return self._cursor.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


@pytest.fixture
def today_unreadable() -> type[_TodayUnreadable]:
    return _TodayUnreadable
