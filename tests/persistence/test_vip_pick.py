"""Public live and completed reads put followed VIP contests first.

Start times are stored in the system's local time, so every test runs on Eastern time unless it says
otherwise. ``LIVE_NOW`` is 8 PM ET on Dec 27.
"""

import datetime
import sqlite3

import pytest
from persistence.builders import complete_contest, insert_contest

from dk_results.domain.sport import NBASport
from dk_results.persistence.completed_contests import completed_after, completed_primary_contest_ids
from dk_results.persistence.contestdatabase import ContestDatabase
from tests.clock_lock import local_tz

LIVE_NOW = datetime.datetime(2026, 12, 28, 1, 0, tzinfo=datetime.UTC)
LONG_AGO = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.UTC)
ONE_PM = "2026-12-27 13:00:00"
FOUR_PM = "2026-12-27 16:00:00"
TODAY = "2026-12-27 19:00:00"
YESTERDAY = "2026-12-26 19:00:00"


@pytest.fixture(autouse=True)
def eastern():
    with local_tz("America/New_York"):
        yield


def _add(db, contests, sport="NBA"):
    """Insert (dk_id, fee, start, followed) contests, marking the followed ones as before their lock."""
    for dk_id, fee, start, followed in contests:
        insert_contest(db, dk_id=dk_id, sport=sport, entry_fee=fee, start_date=start)
        if followed:
            db.conn.execute("UPDATE contests SET vip_followed=1 WHERE dk_id=?", (dk_id,))


def _live(db, sport="NBA", now=LIVE_NOW):
    row = db.get_live_contest(sport, now=now)
    return row[0] if row else None


# (contests, the live pick)
CASES = {
    "a-cheap-followed-contest-beats-a-dear-one": ([(1, 25, TODAY, False), (2, 2, TODAY, True)], 2),
    "nothing-followed-keeps-the-old-pick": ([(1, 25, TODAY, False), (2, 2, TODAY, False)], 1),
    "stays-with-the-earlier-of-two-followed": ([(1, 2, ONE_PM, True), (2, 25, FOUR_PM, True)], 1),
    "fee-breaks-a-tie-on-start": ([(1, 2, ONE_PM, True), (2, 25, ONE_PM, True)], 2),
    "yesterdays-stuck-unfollowed": ([(1, 25, YESTERDAY, False), (2, 2, TODAY, True)], 2),
    "yesterdays-stuck-followed-against-todays-followed": ([(1, 50, YESTERDAY, True), (2, 2, TODAY, True)], 2),
    "yesterdays-stuck-followed-against-todays-unfollowed": ([(1, 2, YESTERDAY, True), (2, 25, TODAY, False)], 1),
}


@pytest.mark.parametrize("minutes", [-61, 61], ids=["before-eastern-midnight", "after-eastern-midnight"])
@pytest.mark.parametrize(("contests", "expected"), CASES.values(), ids=CASES.keys())
def test_the_live_pick(contest_db, contests, expected, minutes):
    _add(contest_db, contests)
    midnight = datetime.datetime(2026, 12, 28, 5, 0, tzinfo=datetime.UTC)
    now = midnight + datetime.timedelta(minutes=minutes)

    assert _live(contest_db, now=now) == expected
    assert contest_db.get_live_contest_candidates("NBA", now=now)[0].dk_id == expected
    assert [row[0] for row in contest_db.get_live_contests(["NBA"], now=now)] == [expected]


@pytest.mark.parametrize(("saturday_followed", "expected"), [(False, 1), (True, 2)], ids=["without", "with-a-vip"])
def test_a_golf_contest_against_a_later_one(contest_db, saturday_followed, expected):
    thursday, saturday = (1, 10, "2026-12-24 07:00:00", True), (2, 25, "2026-12-26 07:00:00", saturday_followed)
    _add(contest_db, [thursday, saturday], sport="GOLF")

    assert _live(contest_db, "GOLF") == expected


def test_the_next_followed_contest_takes_over_when_one_finishes(contest_db):
    _add(contest_db, [(1, 2, ONE_PM, True), (2, 5, FOUR_PM, True), (3, 25, TODAY, False)])
    picks = []
    for dk_id in (1, 2):
        picks.append(_live(contest_db))
        complete_contest(contest_db, dk_id, LIVE_NOW)
    picks.append(_live(contest_db))

    assert picks == [1, 2, 3]


def test_the_day_is_eastern_wherever_the_clock(contest_db):
    with local_tz("UTC"):
        # Stored UTC: both started on Dec 27 ET, the second after midnight UTC.
        _add(contest_db, [(1, 25, "2026-12-27 23:00:00", True), (2, 2, "2026-12-28 00:30:00", True)])

        assert _live(contest_db) == 1


def test_completed_reads_show_what_was_followed(contest_db):
    _add(contest_db, [(1, 25, TODAY, False), (2, 2, ONE_PM, True), (3, 25, FOUR_PM, True)])
    for hours, dk_id in enumerate((2, 3, 1)):
        complete_contest(contest_db, dk_id, LIVE_NOW + datetime.timedelta(hours=hours))
    now = LIVE_NOW + datetime.timedelta(hours=3)

    row = contest_db.get_recently_completed_contest("NBA", now=now)
    cutoff = completed_after(now, datetime.timedelta(days=1))

    assert row is not None
    assert (row[0], row[-1]) == (3, FOUR_PM)
    assert completed_primary_contest_ids(contest_db.conn, NBASport, cutoff) == [3]


@pytest.mark.parametrize("finish_order", [(1, 2), (2, 1)], ids=["1pm-first", "4pm-first"])
def test_the_completed_reads_wait_for_both_followed_and_keep_the_last_to_finish(contest_db, finish_order):
    _add(contest_db, [(1, 2, ONE_PM, True), (2, 25, FOUR_PM, True)])
    first, last = finish_order
    cutoff = completed_after(LIVE_NOW, datetime.timedelta(days=1))

    complete_contest(contest_db, first, LIVE_NOW)
    assert completed_primary_contest_ids(contest_db.conn, NBASport, cutoff) == []
    assert _live(contest_db) == last

    complete_contest(contest_db, last, LIVE_NOW + datetime.timedelta(hours=1))
    row = contest_db.get_recently_completed_contest("NBA", now=LIVE_NOW + datetime.timedelta(hours=2))
    assert row is not None
    assert row[0] == last
    assert completed_primary_contest_ids(contest_db.conn, NBASport, cutoff) == [last]


def test_recent_results_keep_each_days_own_pick(contest_db):
    _add(contest_db, [(1, 25, YESTERDAY, False), (2, 2, YESTERDAY, True), (3, 25, TODAY, False)])
    for dk_id in (1, 2, 3):
        complete_contest(contest_db, dk_id, LIVE_NOW + datetime.timedelta(minutes=dk_id))
    cutoff = completed_after(LIVE_NOW, datetime.timedelta(days=1))

    assert completed_primary_contest_ids(contest_db.conn, NBASport, cutoff) == [3, 2]


def test_marking_moves_only_among_contests_still_to_start(contest_db):
    _add(contest_db, [(1, 25, ONE_PM, True), (2, 2, FOUR_PM, True), (3, 2, TODAY, False)])
    two_pm = datetime.datetime(2026, 12, 27, 19, 0, tzinfo=datetime.UTC)

    contest_db.follow_upcoming_contest("NBA", 3, now=two_pm)

    marked = contest_db.conn.execute("SELECT dk_id FROM contests WHERE vip_followed ORDER BY dk_id").fetchall()
    assert marked == [(1,), (3,)]


def test_a_database_without_the_column_reads_as_before_until_the_schema_is_updated():
    db = ContestDatabase.from_connection(sqlite3.connect(":memory:"))
    db.ensure_schema()
    db.conn.execute("ALTER TABLE contests DROP COLUMN vip_followed")
    _add(db, [(1, 25, TODAY, False), (2, 2, TODAY, False)])
    complete_contest(db, 2, LIVE_NOW)
    cutoff = completed_after(LIVE_NOW, datetime.timedelta(days=1))

    assert _live(db) == 1
    completed = db.get_recently_completed_contest("NBA", now=LIVE_NOW)
    assert completed is not None
    assert completed[0] == 2
    assert completed_primary_contest_ids(db.conn, NBASport, cutoff) == []

    db.ensure_schema()
    db.follow_upcoming_contest("NBA", 1, now=LONG_AGO)

    assert db.conn.execute("SELECT dk_id FROM contests WHERE vip_followed").fetchall() == [(1,)]
    db.close()
