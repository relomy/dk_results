"""The live pick, and the completed reads that follow it, put a contest with a saved VIP first.

Start times are stored in the system's local time, so every test runs on Eastern time unless it says
otherwise. ``LIVE_NOW`` is 8 PM ET on Dec 27.
"""

import datetime

import pytest
from persistence.builders import complete_contest, insert_contest

from dk_results.domain.sport import NBASport
from dk_results.persistence.completed_contests import completed_after, completed_primary_contest_ids
from dk_results.persistence.notification_store import NotificationStore, VipScan
from tests.clock_lock import local_tz

LIVE_NOW = datetime.datetime(2026, 12, 28, 1, 0, tzinfo=datetime.UTC)
TODAY = "2026-12-27 19:00:00"
YESTERDAY = "2026-12-26 19:00:00"


@pytest.fixture(autouse=True)
def eastern():
    with local_tz("America/New_York"):
        yield


def _add(db, dk_id, fee, start=TODAY, *, names=None):
    insert_contest(db, dk_id=dk_id, entry_fee=fee, start_date=start)
    if names is not None:
        stamp = datetime.datetime(2026, 12, 27, 18, 55)
        NotificationStore(db.conn).save_vip_scan(dk_id, VipScan(names, True, 1, stamp, stamp))


def _live(db, now=LIVE_NOW):
    row = db.get_live_contest("NBA", now=now)
    return row[0] if row else None


def test_a_cheaper_contest_with_a_vip_is_the_live_pick(contest_db):
    _add(contest_db, 1, 25, names=())
    _add(contest_db, 2, 10)
    _add(contest_db, 3, 2, names=("vipone",))

    assert _live(contest_db) == 3
    assert [c.dk_id for c in contest_db.get_live_contest_candidates("NBA", now=LIVE_NOW)] == [3, 1, 2]
    assert [row[0] for row in contest_db.get_live_contests(["NBA"], now=LIVE_NOW)] == [3]


def test_several_vip_contests_keep_the_selection_order(contest_db):
    _add(contest_db, 1, 50)
    _add(contest_db, 2, 2, names=("vipone",))
    _add(contest_db, 3, 25, names=("viptwo",))

    assert _live(contest_db) == 3


def test_with_no_saved_vip_the_pick_is_unchanged(contest_db):
    _add(contest_db, 1, 25, names=())
    _add(contest_db, 2, 2)

    assert _live(contest_db) == 1


def test_a_database_without_the_scan_table_keeps_the_pick(contest_db):
    _add(contest_db, 1, 25)
    _add(contest_db, 2, 2)

    assert _live(contest_db) == 1


# (contests as (dk_id, fee, start, has a VIP), expected pick), both sides of Eastern midnight.
SPAN_CASES = {
    "stuck-contest-without-a-vip": ([(1, 25, YESTERDAY, False), (2, 2, TODAY, True)], 2),
    "stuck-vip-does-not-beat-todays-vip": ([(1, 50, YESTERDAY, True), (2, 25, TODAY, True)], 2),
    "vip-older-than-the-span-is-ignored": ([(1, 25, TODAY, False), (2, 2, YESTERDAY, True)], 1),
    "vip-inside-the-span-still-counts": ([(1, 25, TODAY, False), (2, 2, "2026-12-26 19:05:00", True)], 2),
}


@pytest.mark.parametrize("now", [datetime.datetime(2026, 12, 28, 4, 59), datetime.datetime(2026, 12, 28, 5, 1)])
@pytest.mark.parametrize(("contests", "expected"), SPAN_CASES.values(), ids=SPAN_CASES.keys())
def test_which_contests_a_vip_counts_in(contest_db, contests, expected, now):
    for dk_id, fee, start, has_vip in contests:
        _add(contest_db, dk_id, fee, start, names=("vipone",) if has_vip else None)

    assert _live(contest_db, now.replace(tzinfo=datetime.UTC)) == expected


@pytest.mark.parametrize(("sport", "expected"), [("GOLF", 1), ("NBA", 2)], ids=["golf-runs-for-days", "nba-does-not"])
def test_a_multi_day_contest_keeps_its_vip_for_the_sports_span(contest_db, sport, expected):
    insert_contest(contest_db, dk_id=1, sport=sport, entry_fee=10, start_date="2026-12-24 07:00:00")
    insert_contest(contest_db, dk_id=2, sport=sport, entry_fee=25, start_date="2026-12-26 07:00:00")
    stamp = datetime.datetime(2026, 12, 24, 6, 55)
    NotificationStore(contest_db.conn).save_vip_scan(1, VipScan(("vipone",), True, 1, stamp, stamp))

    row = contest_db.get_live_contest(sport, now=LIVE_NOW)

    assert row is not None
    assert row[0] == expected


def test_an_unreadable_start_is_skipped(contest_db):
    _add(contest_db, 1, 25)
    _add(contest_db, 2, 2, "2026-12-27 nonsense", names=("vipone",))
    _add(contest_db, 3, 2, names=("viptwo",))

    assert _live(contest_db) == 3


def test_completed_reads_prefer_the_contest_with_the_vip(contest_db):
    _add(contest_db, 1, 25)
    _add(contest_db, 2, 2, names=("vipone",))
    for dk_id in (1, 2):
        complete_contest(contest_db, dk_id, LIVE_NOW)

    row = contest_db.get_recently_completed_contest("NBA", now=LIVE_NOW)
    cutoff = completed_after(LIVE_NOW, datetime.timedelta(days=1))

    assert row is not None
    assert (row[0], row[-1]) == (2, TODAY)
    assert completed_primary_contest_ids(contest_db.conn, NBASport, cutoff) == [2]


def test_recent_results_keep_each_days_own_pick(contest_db):
    _add(contest_db, 1, 25, YESTERDAY)
    _add(contest_db, 2, 2, YESTERDAY, names=("vipone",))
    _add(contest_db, 3, 25)
    for dk_id in (1, 2, 3):
        complete_contest(contest_db, dk_id, LIVE_NOW + datetime.timedelta(minutes=dk_id))
    cutoff = completed_after(LIVE_NOW, datetime.timedelta(days=1))

    assert completed_primary_contest_ids(contest_db.conn, NBASport, cutoff) == [3, 2]
