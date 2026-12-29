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


@pytest.mark.parametrize(
    ("first_start", "expected"),
    [(TODAY, 1), (YESTERDAY, 2)],
    ids=["another-days-vip-does-not-displace-today", "the-default-picks-day-counts"],
)
def test_which_days_a_vip_counts_for(contest_db, first_start, expected):
    _add(contest_db, 1, 25, first_start)
    _add(contest_db, 2, 2, YESTERDAY, names=("vipone",))

    assert _live(contest_db) == expected


def test_todays_vip_counts_while_yesterdays_contest_is_the_default(contest_db):
    _add(contest_db, 1, 25, YESTERDAY)
    _add(contest_db, 2, 2, TODAY, names=("vipone",))

    assert _live(contest_db) == 2


def test_the_day_is_eastern_wherever_the_clock(contest_db):
    with local_tz("UTC"):
        # Stored UTC: both started on Dec 27 ET, the second after midnight UTC.
        _add(contest_db, 1, 25, "2026-12-27 23:00:00")
        _add(contest_db, 2, 2, "2026-12-28 00:30:00", names=("vipone",))

        assert _live(contest_db) == 2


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
