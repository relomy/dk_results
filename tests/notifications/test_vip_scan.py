"""Scanning today's contests for VIPs, and the upcoming pick the saved names drive."""

import datetime
import sqlite3

import pytest
from persistence.builders import insert_contest

from dk_results.domain.sport import NBASport
from dk_results.notifications.vip_presence import VIP_ENTRANT_PAGE_LIMIT, VIP_PRESENT, EntrantRead, read_vip_entrants
from dk_results.notifications.vip_scan import VipScanner, as_announced, pick_upcoming_contest
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore, VipScan
from tests.clock_lock import local_tz

VIPS = ["VipOne", "VipTwo"]
TODAY_7PM = "2026-12-27 19:00:00"
TOMORROW = "2026-12-28 19:00:00"


@pytest.fixture(autouse=True)
def eastern():
    with local_tz("America/New_York"):
        yield


def _at(hour: int, minute: int = 0) -> datetime.datetime:
    """A moment on 2026-12-27 Eastern (UTC-5)."""
    return datetime.datetime(2026, 12, 27, hour, minute, tzinfo=datetime.timezone(datetime.timedelta(hours=-5)))


def _page(*names: str) -> str:
    return "".join(f'<div data-un="{name}"></div>' for name in names)


class Entrants:
    """Entrant pages by contest id; a page that is an exception is raised."""

    def __init__(self, contests: dict[int, list] | None = None) -> None:
        self.contests = contests or {}
        self.calls: list[tuple[int, int]] = []

    def get_contest_entrants_page(self, contest_id, page_no, timeout=None, session=None) -> str:
        self.calls.append((contest_id, page_no))
        pages = self.contests.get(contest_id, [])
        page = pages[page_no - 1] if page_no <= len(pages) else ""
        if isinstance(page, Exception):
            raise page
        return page

    def get_contest_detail(self, dk_id, timeout=None):
        return {}

    def get_leaderboard(self, contest_id, timeout=None, session=None):
        return {}

    def read(self) -> list[int]:
        """The contests read, in order, once each."""
        return list(dict.fromkeys(dk_id for dk_id, _page_no in self.calls))


@pytest.fixture
def db():
    database = ContestDatabase.from_connection(sqlite3.connect(":memory:"))
    database.ensure_schema()
    yield database
    database.close()


@pytest.fixture
def store(db):
    return NotificationStore(db.conn)


def _add(db, dk_id: int, fee: int = 25, start: str = TODAY_7PM, **kwargs) -> None:
    insert_contest(db, dk_id=dk_id, entry_fee=fee, start_date=start, status="UPCOMING", **kwargs)


def _scan(db, store, entrants, now, vips=VIPS) -> None:
    VipScanner(contest_db=db, results=entrants, sport_choices={"NBA": NBASport}, vips=vips, now=now).run(store)


def _pick(db, store, now) -> int | None:
    row = pick_upcoming_contest(db, store, NBASport, now)
    return row[0] if row else None


# ── Reading entrants ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        ([_page("viptwo", "x"), _page("VIPONE")], EntrantRead(("VipOne", "VipTwo"), True, 2)),
        ([_page("x")], EntrantRead((), True, 1)),
        ([], EntrantRead((), False, 0)),
        ([_page("vipone"), RuntimeError("boom")], EntrantRead(("VipOne",), False, 1, failed=True)),
        (["<div data-un=broken></div>"], EntrantRead((), False, 0, failed=True)),
        ([_page("x")] * VIP_ENTRANT_PAGE_LIMIT, EntrantRead((), False, VIP_ENTRANT_PAGE_LIMIT)),
    ],
    ids=["all-pages", "nobody", "no-entrants-at-all", "failed-page", "ambiguous-page", "page-cap"],
)
def test_read_vip_entrants(pages, expected):
    assert read_vip_entrants(Entrants({1: pages}), 1, VIPS) == expected


# ── The pick ─────────────────────────────────────────────────────────────────


def test_a_cheap_contest_with_a_vip_beats_a_dearer_one_without(db, store):
    _add(db, 1, fee=25)
    _add(db, 2, fee=2)
    entrants = Entrants({1: [_page("x")], 2: [_page("vipone")]})
    _scan(db, store, entrants, _at(18))
    assert entrants.read() == [1, 2]
    assert _pick(db, store, _at(18)) == 2
    assert store.get_presence(2)[0] == VIP_PRESENT
    assert store.get_presence(1) is None


def test_scanning_stops_at_the_first_contest_with_a_vip_and_reads_all_of_it(db, store):
    _add(db, 1, fee=10)
    _add(db, 2, fee=2)
    entrants = Entrants({1: [_page("vipone"), _page("viptwo")], 2: [_page("vipone")]})
    _scan(db, store, entrants, _at(18))
    assert entrants.read() == [1]
    assert store.get_vip_scan(1).names == ("VipOne", "VipTwo")


@pytest.mark.parametrize("pages", [[_page("x")], [RuntimeError("boom")]], ids=["absent", "unknown"])
def test_with_no_confirmed_vip_the_existing_pick_stays(db, store, pages):
    _add(db, 1, fee=25)
    _add(db, 2, fee=2)
    _scan(db, store, Entrants({1: pages, 2: pages}), _at(18))
    assert _pick(db, store, _at(18)) == 1


def test_a_later_day_never_replaces_today(db, store):
    """2026-12-27: tomorrow's qualifying contest must not take over from tonight's cheap ones."""
    _add(db, 1, fee=1, entries=200)
    _add(db, 2, fee=1, entries=100)
    _add(db, 3, fee=25, start=TOMORROW)
    entrants = Entrants({2: [_page("vipone")], 3: [_page("vipone")]})
    _scan(db, store, entrants, _at(18, 3))
    assert entrants.read() == [1, 2]
    assert _pick(db, store, _at(18, 3)) == 2
    assert _pick(db, store, _at(19)) == 3


def test_today_is_the_eastern_date(db, store):
    _add(db, 1, fee=1, start="2026-12-27 23:59:00")
    _add(db, 2, fee=25, start="2026-12-28 00:00:00")
    assert _pick(db, store, _at(23)) == 1


def test_today_is_the_eastern_date_wherever_the_clock_is_set(db, store):
    """With local time at UTC, a 7 PM Eastern start is stored as the next day's midnight."""
    _add(db, 1, fee=1, start="2026-12-28 00:00:00")
    _add(db, 2, fee=25, start="2026-12-29 00:00:00")
    with local_tz("UTC"):
        assert _pick(db, store, _at(18)) == 1


def test_no_contest_picks_nothing(db, store):
    assert _pick(db, store, _at(12)) is None


def test_no_vips_configured_reads_nothing(db, store):
    _add(db, 1)
    entrants = Entrants()
    _scan(db, store, entrants, _at(18), vips=[])
    assert entrants.calls == []


def test_one_sport_failing_does_not_raise(db, store, caplog):
    _add(db, 1, start="2026-12-27 garbled")
    _scan(db, store, Entrants(), _at(12))
    assert "vip scan failed for NBA" in caplog.messages


# ── How often ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("first", "again", "rereads"),
    [
        ((12, 0), (12, 50), False),
        ((12, 0), (12, 55), True),
        ((18, 0), (18, 10), True),
        ((17, 50), (18, 0), True),
    ],
    ids=["within-the-hour", "an-hour-on", "every-run-in-the-last-hour", "as-the-last-hour-opens"],
)
def test_how_often_a_contest_is_read(db, store, first, again, rereads):
    _add(db, 1)
    entrants = Entrants({1: [_page("x")]})
    _scan(db, store, entrants, _at(*first))
    entrants.calls.clear()
    _scan(db, store, entrants, _at(*again))
    assert bool(entrants.calls) is rereads


@pytest.mark.parametrize(
    ("first", "again", "rereads"),
    [
        ((12, 0), (13, 50), False),
        ((12, 0), (13, 55), True),
        ((18, 0), (18, 10), False),
        ((18, 0), (18, 20), True),
    ],
)
def test_a_large_field_without_a_vip_is_read_less_often(db, store, first, again, rereads):
    _add(db, 1)
    entrants = Entrants({1: [_page("x")] * 11})
    _scan(db, store, entrants, _at(*first))
    entrants.calls.clear()
    _scan(db, store, entrants, _at(*again))
    assert bool(entrants.calls) is rereads


def test_a_contest_read_earlier_with_a_vip_still_stops_the_scan(db, store):
    _add(db, 1)
    _add(db, 2, fee=2)
    entrants = Entrants({1: [_page("vipone")]})
    _scan(db, store, entrants, _at(12))
    entrants.calls.clear()
    _scan(db, store, entrants, _at(12, 10))
    assert entrants.calls == []


# ── A slow or failing DraftKings ─────────────────────────────────────────────


class Timed(Entrants):
    """Entrants whose every page takes ``seconds`` on its own monotonic clock."""

    def __init__(self, contests: dict[int, list], seconds: float) -> None:
        super().__init__(contests)
        self.seconds = seconds
        self.elapsed = 0.0

    def get_contest_entrants_page(self, contest_id, page_no, timeout=None, session=None) -> str:
        self.elapsed += self.seconds
        return super().get_contest_entrants_page(contest_id, page_no)


def _timed_scan(db, store, entrants: Timed, now) -> None:
    VipScanner(
        contest_db=db,
        results=entrants,
        sport_choices={"NBA": NBASport},
        vips=VIPS,
        now=now,
        monotonic=lambda: entrants.elapsed,
    ).run(store)


def test_a_run_reads_for_three_minutes_and_the_next_starts_with_the_rest(db, store):
    for dk_id, fee in ((1, 25), (2, 10), (3, 5)):
        _add(db, dk_id, fee=fee)
    entrants = Timed({dk_id: [_page("x")] for dk_id in (1, 2, 3)}, seconds=70)
    _timed_scan(db, store, entrants, _at(18))
    assert entrants.calls == [(1, 1), (1, 2), (2, 1)]
    assert store.get_vip_scan(2) is None
    entrants.calls.clear()
    _timed_scan(db, store, entrants, _at(18, 10))
    assert entrants.read() == [2, 3]


def test_a_read_too_long_for_one_run_is_recorded(db, store):
    _add(db, 1)
    entrants = Timed({1: [_page("x")] * 30}, seconds=60)
    _timed_scan(db, store, entrants, _at(18))
    assert len(entrants.calls) == 3
    assert store.get_vip_scan(1).pages == 3


def test_repeated_failures_end_the_run(db, store, caplog):
    for dk_id in range(1, 6):
        _add(db, dk_id)
    entrants = Entrants({dk_id: [RuntimeError("boom")] for dk_id in range(1, 6)})
    _scan(db, store, entrants, _at(18))
    assert len(entrants.calls) == 3
    assert "vip_scan stopped early read=3 failures=3" in caplog.messages
    entrants.calls.clear()
    _scan(db, store, entrants, _at(18, 10))
    assert entrants.read()[:2] == [2, 1]


def test_a_contest_that_cannot_be_saved_does_not_stop_the_run(db, store, caplog, monkeypatch):
    _add(db, 1)
    _add(db, 2, fee=2)
    save = store.save_vip_scan

    def failing_once(dk_id, scan):
        monkeypatch.setattr(store, "save_vip_scan", save)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "save_vip_scan", failing_once)
    _scan(db, store, Entrants({1: [_page("x")], 2: [_page("x")]}), _at(18))
    assert store.get_vip_scan(2) is not None
    assert "vip scan failed for NBA dk_id=1" in caplog.messages


def test_an_incomplete_read_keeps_the_larger_page_count(db, store):
    _add(db, 1)
    entrants = Entrants({1: [_page("x")] * 30})
    _scan(db, store, entrants, _at(18))
    entrants.contests[1] = [_page("x")] * 3 + [RuntimeError("boom")]
    _scan(db, store, entrants, _at(18, 20))
    assert store.get_vip_scan(1).pages == 30


@pytest.mark.parametrize(("age", "complete"), [(75, True), (76, False)])
def test_an_old_complete_read_is_announced_as_partial(age, complete):
    read_at = datetime.datetime(2026, 12, 27, 12, 0)
    scan = VipScan(("VipOne",), True, 1, read_at, read_at)
    announced = as_announced(scan, read_at + datetime.timedelta(minutes=age))
    assert announced is not None
    assert announced.complete is complete


# ── What is kept ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("second", "names", "complete", "rescanned"),
    [
        ([_page("viptwo")], ("VipTwo",), True, True),
        ([_page("x")], (), True, True),
        ([_page("viptwo"), RuntimeError("boom")], ("VipOne", "VipTwo"), False, True),
        ([RuntimeError("boom")], ("VipOne",), True, False),
    ],
    ids=["replaced", "withdrawn", "cut-short-adds", "failed-keeps"],
)
def test_names_are_refreshed_until_lock(db, store, second, names, complete, rescanned):
    _add(db, 1)
    entrants = Entrants({1: [_page("vipone")]})
    _scan(db, store, entrants, _at(18, 0))
    entrants.contests[1] = second
    _scan(db, store, entrants, _at(18, 10))
    scanned_at = datetime.datetime(2026, 12, 27, 18, 10 if rescanned else 0)
    assert store.get_vip_scan(1) == VipScan(names, complete, 1, scanned_at, datetime.datetime(2026, 12, 27, 18, 10))


def test_a_first_failed_read_records_only_the_attempt(db, store):
    _add(db, 1)
    _scan(db, store, Entrants({1: [RuntimeError("boom")]}), _at(12))
    assert store.get_vip_scan(1) == VipScan((), False, 0, None, datetime.datetime(2026, 12, 27, 12, 0))


# ── A database that cannot be read ───────────────────────────────────────────


def test_a_locked_scan_table_does_not_escape_the_scan(db, store, monkeypatch):
    _add(db, 1)

    def locked(dk_id):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "get_vip_scan", locked)

    _scan(db, store, Entrants(), _at(12))


class TodayUnreadable:
    """A connection on which only the query for today's contests fails."""

    def __init__(self, conn) -> None:
        self._conn = conn

    def cursor(self):
        return _TodayUnreadableCursor(self._conn.cursor())


class _TodayUnreadableCursor:
    def __init__(self, cursor) -> None:
        self._cursor = cursor

    def execute(self, sql, params=()):
        if "start_date < ?" in sql:
            raise sqlite3.OperationalError("database is locked")
        return self._cursor.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


def test_a_day_that_cannot_be_read_is_not_replaced_by_tomorrows(db, store):
    _add(db, 1)
    _add(db, 2, start=TOMORROW)
    conn = db.conn
    db.conn = TodayUnreadable(conn)
    entrants = Entrants()

    try:
        _scan(db, store, entrants, _at(12))
        assert pick_upcoming_contest(db, store, NBASport, _at(12)) is None
        assert entrants.calls == []
    finally:
        db.conn = conn
