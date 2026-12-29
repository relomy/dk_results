"""Scanning today's contests for VIPs, and the upcoming pick the saved names drive."""

import datetime
import logging
import sqlite3

import pytest

from dk_results.domain.sport import NBASport
from dk_results.notifications.vip_presence import VIP_ENTRANT_PAGE_LIMIT, VIP_PRESENT, EntrantRead, read_vip_entrants
from dk_results.notifications.vip_scan import as_announced, pick_upcoming_contest
from dk_results.persistence.notification_store import VipScan
from tests.clock_lock import local_tz

pytestmark = pytest.mark.usefixtures("eastern")

TOMORROW = "2026-12-28 19:00:00"


def _pick(db, store, now) -> int | None:
    row = pick_upcoming_contest(db, store, NBASport, now)
    return row[0] if row else None


# ── Reading entrants ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        ([("viptwo", "x"), ("VIPONE",)], EntrantRead(("VipOne", "VipTwo"), True, 2)),
        ([("x",)], EntrantRead((), True, 1)),
        ([], EntrantRead((), False, 0)),
        ([("vipone",), RuntimeError("boom")], EntrantRead(("VipOne",), False, 1, failed=True)),
        (["<div data-un=broken></div>"], EntrantRead((), False, 0, failed=True)),
        ([("x",)] * VIP_ENTRANT_PAGE_LIMIT, EntrantRead((), False, VIP_ENTRANT_PAGE_LIMIT)),
    ],
    ids=["all-pages", "nobody", "no-entrants-at-all", "failed-page", "ambiguous-page", "page-cap"],
)
def test_read_vip_entrants(pages, expected, make_entrants):
    assert read_vip_entrants(make_entrants({1: pages}), 1, ["VipOne", "VipTwo"]) == expected


# ── The pick ─────────────────────────────────────────────────────────────────


def test_a_cheap_contest_with_a_vip_beats_a_dearer_one_without(db, store, make_entrants, at, add_contest, scan):
    add_contest(1, fee=25)
    add_contest(2, fee=2)
    entrants = make_entrants({1: [("x",)], 2: [("vipone",)]})
    scan(entrants, at(18))
    assert entrants.read() == [1, 2]
    assert _pick(db, store, at(18)) == 2
    assert store.get_presence(2)[0] == VIP_PRESENT
    assert store.get_presence(1) is None


def test_scanning_stops_at_the_first_contest_with_a_vip_and_reads_all_of_it(
    db, store, make_entrants, at, add_contest, scan
):
    add_contest(1, fee=10)
    add_contest(2, fee=2)
    entrants = make_entrants({1: [("vipone",), ("viptwo",)], 2: [("vipone",)]})
    scan(entrants, at(18))
    assert entrants.read() == [1]
    assert store.get_vip_scan(1).names == ("VipOne", "VipTwo")


@pytest.mark.parametrize("pages", [[("x",)], [RuntimeError("boom")]], ids=["absent", "unknown"])
def test_with_no_confirmed_vip_the_existing_pick_stays(db, store, pages, make_entrants, at, add_contest, scan):
    add_contest(1, fee=25)
    add_contest(2, fee=2)
    scan(make_entrants({1: pages, 2: pages}), at(18))
    assert _pick(db, store, at(18)) == 1


def test_a_later_day_never_replaces_today(db, store, make_entrants, at, add_contest, scan):
    """2026-12-27: tomorrow's qualifying contest must not take over from tonight's cheap ones."""
    add_contest(1, fee=1, entries=200)
    add_contest(2, fee=1, entries=100)
    add_contest(3, fee=25, start=TOMORROW)
    entrants = make_entrants({2: [("vipone",)], 3: [("vipone",)]})
    scan(entrants, at(18, 3))
    assert entrants.read() == [1, 2]
    assert _pick(db, store, at(18, 3)) == 2
    assert _pick(db, store, at(19)) == 3


def test_today_is_the_eastern_date(db, store, at, add_contest):
    add_contest(1, fee=1, start="2026-12-27 23:59:00")
    add_contest(2, fee=25, start="2026-12-28 00:00:00")
    assert _pick(db, store, at(23)) == 1


def test_today_is_the_eastern_date_wherever_the_clock_is_set(db, store, at, add_contest):
    """With local time at UTC, a 7 PM Eastern start is stored as the next day's midnight."""
    add_contest(1, fee=1, start="2026-12-28 00:00:00")
    add_contest(2, fee=25, start="2026-12-29 00:00:00")
    with local_tz("UTC"):
        assert _pick(db, store, at(18)) == 1


def test_no_contest_picks_nothing(db, store, at):
    assert _pick(db, store, at(12)) is None


def test_no_vips_configured_reads_nothing(db, store, make_entrants, at, add_contest, scan):
    add_contest(1)
    entrants = make_entrants()
    scan(entrants, at(18), vips=[])
    assert entrants.calls == []


def test_one_sport_failing_does_not_raise(db, store, caplog, make_entrants, at, add_contest, scan):
    add_contest(1, start="2026-12-27 garbled")
    scan(make_entrants(), at(12))
    assert ("dk_results.notifications.vip_scan", logging.ERROR, "vip scan failed for NBA") in caplog.record_tuples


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
def test_how_often_a_contest_is_read(db, store, first, again, rereads, make_entrants, at, add_contest, scan):
    add_contest(1)
    entrants = make_entrants({1: [("x",)]})
    scan(entrants, at(*first))
    entrants.calls.clear()
    scan(entrants, at(*again))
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
def test_a_large_field_without_a_vip_is_read_less_often(
    db, store, first, again, rereads, make_entrants, at, add_contest, scan
):
    add_contest(1)
    entrants = make_entrants({1: [("x",)] * 11})
    scan(entrants, at(*first))
    entrants.calls.clear()
    scan(entrants, at(*again))
    assert bool(entrants.calls) is rereads


def test_a_contest_read_earlier_with_a_vip_still_stops_the_scan(db, store, make_entrants, at, add_contest, scan):
    add_contest(1)
    add_contest(2, fee=2)
    entrants = make_entrants({1: [("vipone",)]})
    scan(entrants, at(12))
    entrants.calls.clear()
    scan(entrants, at(12, 10))
    assert entrants.calls == []


# ── A slow or failing DraftKings ─────────────────────────────────────────────


def test_a_run_reads_for_three_minutes_and_the_next_starts_with_the_rest(
    db, store, make_entrants, at, add_contest, scan
):
    for dk_id, fee in ((1, 25), (2, 10), (3, 5)):
        add_contest(dk_id, fee=fee)
    entrants = make_entrants({dk_id: [("x",)] for dk_id in (1, 2, 3)}, seconds=70)
    scan(entrants, at(18), monotonic=lambda: entrants.elapsed)
    assert entrants.calls == [(1, 1), (1, 2), (2, 1)]
    assert store.get_vip_scan(2) is None
    entrants.calls.clear()
    scan(entrants, at(18, 10), monotonic=lambda: entrants.elapsed)
    assert entrants.read() == [2, 3]


def test_a_read_too_long_for_one_run_is_recorded(db, store, make_entrants, at, add_contest, scan):
    add_contest(1)
    entrants = make_entrants({1: [("x",)] * 30}, seconds=60)
    scan(entrants, at(18), monotonic=lambda: entrants.elapsed)
    assert len(entrants.calls) == 3
    assert store.get_vip_scan(1).pages == 3


def test_repeated_failures_end_the_run(db, store, caplog, make_entrants, at, add_contest, scan):
    for dk_id in range(1, 6):
        add_contest(dk_id)
    entrants = make_entrants({dk_id: [RuntimeError("boom")] for dk_id in range(1, 6)})
    scan(entrants, at(18))
    assert len(entrants.calls) == 3
    assert (
        "dk_results.notifications.vip_scan",
        logging.WARNING,
        "vip_scan stopped early read=3 failures=3",
    ) in caplog.record_tuples
    entrants.calls.clear()
    scan(entrants, at(18, 10))
    assert entrants.read()[:2] == [2, 1]


def test_a_contest_that_cannot_be_saved_does_not_stop_the_run(
    db, store, caplog, monkeypatch, make_entrants, at, add_contest, scan
):
    add_contest(1)
    add_contest(2, fee=2)
    save = store.save_vip_scan

    def failing_once(dk_id, scan):
        monkeypatch.setattr(store, "save_vip_scan", save)
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "save_vip_scan", failing_once)
    scan(make_entrants({1: [("x",)], 2: [("x",)]}), at(18))
    assert store.get_vip_scan(2) is not None
    assert (
        "dk_results.notifications.vip_scan",
        logging.ERROR,
        "vip scan failed for NBA dk_id=1",
    ) in caplog.record_tuples


def test_an_incomplete_read_keeps_the_larger_page_count(db, store, make_entrants, at, add_contest, scan):
    add_contest(1)
    entrants = make_entrants({1: [("x",)] * 30})
    scan(entrants, at(18))
    entrants.contests[1] = [("x",)] * 3 + [RuntimeError("boom")]
    scan(entrants, at(18, 20))
    assert store.get_vip_scan(1).pages == 30


@pytest.mark.parametrize(("age", "complete"), [(75, True), (76, False)])
def test_an_old_complete_read_is_announced_as_partial(age, complete, scan):
    read_at = datetime.datetime(2026, 12, 27, 12, 0)
    scan = VipScan(("VipOne",), True, 1, read_at, read_at)
    announced = as_announced(scan, read_at + datetime.timedelta(minutes=age))
    assert announced is not None
    assert announced.complete is complete


# ── What is kept ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("second", "names", "complete", "rescanned"),
    [
        ([("viptwo",)], ("VipTwo",), True, True),
        ([("x",)], (), True, True),
        ([("viptwo",), RuntimeError("boom")], ("VipOne", "VipTwo"), False, True),
        ([RuntimeError("boom")], ("VipOne",), True, False),
    ],
    ids=["replaced", "withdrawn", "cut-short-adds", "failed-keeps"],
)
def test_names_are_refreshed_until_lock(
    db, store, second, names, complete, rescanned, make_entrants, at, add_contest, scan
):
    add_contest(1)
    entrants = make_entrants({1: [("vipone",)]})
    scan(entrants, at(18, 0))
    entrants.contests[1] = second
    scan(entrants, at(18, 10))
    scanned_at = datetime.datetime(2026, 12, 27, 18, 10 if rescanned else 0)
    assert store.get_vip_scan(1) == VipScan(names, complete, 1, scanned_at, datetime.datetime(2026, 12, 27, 18, 10))


def test_a_first_failed_read_records_only_the_attempt(db, store, make_entrants, at, add_contest, scan):
    add_contest(1)
    scan(make_entrants({1: [RuntimeError("boom")]}), at(12))
    assert store.get_vip_scan(1) == VipScan((), False, 0, None, datetime.datetime(2026, 12, 27, 12, 0))


# ── A database that cannot be read ───────────────────────────────────────────


def test_a_locked_scan_table_does_not_escape_the_scan(db, store, monkeypatch, make_entrants, at, add_contest, scan):
    add_contest(1)

    def locked(dk_id):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store, "get_vip_scan", locked)

    scan(make_entrants(), at(12))


def test_a_day_that_cannot_be_read_is_not_replaced_by_tomorrows(
    db, store, make_entrants, at, add_contest, scan, today_unreadable
):
    add_contest(1)
    add_contest(2, start=TOMORROW)
    conn = db.conn
    db.conn = today_unreadable(conn)
    entrants = make_entrants()

    try:
        scan(entrants, at(12))
        assert pick_upcoming_contest(db, store, NBASport, at(12)) is None
        assert entrants.calls == []
    finally:
        db.conn = conn
