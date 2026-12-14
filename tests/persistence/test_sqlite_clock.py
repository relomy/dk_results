"""SQLite no longer reads the clock: every time comparison or stamp is bound from the injected ``now``.

The queries used ``datetime('now', 'localtime')``: naive system-local ``YYYY-MM-DD HH:MM:SS``. The bound
value keeps that format and zone, so these tests run at a zone whose local time differs from UTC.
"""

import datetime
import sqlite3
from collections.abc import Callable, Iterator

import pytest
from persistence.builders import insert_contest

from dk_results import clock
from dk_results.notifications import bonus_announcements
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore
from tests.clock_lock import local_tz

MOMENT = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)
LOCAL_NOW = "2026-12-14 21:00:00"  # MOMENT in Asia/Tokyo
JUST_BEFORE = "2026-12-14 20:59:59"
JUST_AFTER = "2026-12-14 21:00:01"


@pytest.fixture(autouse=True)
def tokyo() -> Iterator[None]:
    """Run at UTC+9, so a UTC stamp (the wrong zone) would put the boundary nine hours off."""
    with local_tz("Asia/Tokyo"):
        yield


def test_the_bound_stamp_is_what_sqlite_writes_for_the_same_instant() -> None:
    sqlite_local = sqlite3.connect(":memory:").execute("SELECT datetime('2026-12-14 12:00:00', 'localtime')").fetchone()

    assert (clock.local_stamp(MOMENT), sqlite_local) == (LOCAL_NOW, (LOCAL_NOW,))


@pytest.mark.parametrize(
    ("read", "starts_at", "is_found"),
    [
        pytest.param(lambda db: db.get_live_contest("NBA", now=MOMENT), JUST_BEFORE, True, id="live-started"),
        pytest.param(lambda db: db.get_live_contest("NBA", now=MOMENT), LOCAL_NOW, True, id="live-starting-now"),
        pytest.param(lambda db: db.get_live_contest("NBA", now=MOMENT), JUST_AFTER, False, id="live-not-started"),
        pytest.param(lambda db: db.get_live_contests(["NBA"], now=MOMENT), LOCAL_NOW, True, id="live-list-now"),
        pytest.param(lambda db: db.get_live_contests(["NBA"], now=MOMENT), JUST_AFTER, False, id="live-list-later"),
        pytest.param(lambda db: db.get_live_contests(now=MOMENT), LOCAL_NOW, True, id="live-any-sport-now"),
        pytest.param(lambda db: db.get_live_contests(now=MOMENT), JUST_AFTER, False, id="live-any-sport-later"),
        pytest.param(lambda db: db.get_live_contest_candidates("NBA", now=MOMENT), LOCAL_NOW, True, id="cands-now"),
        pytest.param(lambda db: db.get_live_contest_candidates("NBA", now=MOMENT), JUST_AFTER, False, id="cands-later"),
        pytest.param(lambda db: db.get_incomplete_contests(now=MOMENT), LOCAL_NOW, True, id="incomplete-now"),
        pytest.param(lambda db: db.get_incomplete_contests(now=MOMENT), JUST_AFTER, False, id="incomplete-later"),
        pytest.param(lambda db: db.get_next_upcoming_contest("NBA", now=MOMENT), JUST_AFTER, True, id="upcoming-later"),
        pytest.param(lambda db: db.get_next_upcoming_contest("NBA", now=MOMENT), LOCAL_NOW, False, id="upcoming-now"),
        pytest.param(lambda db: db.get_next_upcoming_contest_any("NBA", now=MOMENT), JUST_AFTER, True, id="any-later"),
        pytest.param(lambda db: db.get_next_upcoming_contest_any("NBA", now=MOMENT), LOCAL_NOW, False, id="any-now"),
    ],
)
def test_a_contest_is_live_up_to_the_injected_local_second_and_upcoming_after_it(
    contest_db: ContestDatabase, read: Callable, starts_at: str, is_found: bool
) -> None:
    insert_contest(contest_db, dk_id=1, start_date=starts_at, positions_paid=None, status="UPCOMING")

    assert bool(read(contest_db)) is is_found


def test_a_presence_verdict_is_stamped_with_the_injected_local_time() -> None:
    conn = sqlite3.connect(":memory:")
    store = NotificationStore(conn)

    store.upsert_presence(7, "present", MOMENT)
    store.upsert_presence(7, "absent", MOMENT + datetime.timedelta(minutes=5))

    assert store.get_presence(7) == ("absent", "2026-12-14 21:05:00")


def test_an_announcement_is_stamped_with_the_injected_local_time() -> None:
    conn = sqlite3.connect(":memory:")
    store = NotificationStore(conn)

    store.record_notification(7, "warning:25", MOMENT)

    assert conn.execute("SELECT announced_at FROM contest_notifications").fetchall() == [(LOCAL_NOW,)]


def test_a_bonus_count_is_stamped_with_the_injected_local_time() -> None:
    conn = sqlite3.connect(":memory:")
    store = bonus_announcements._SqliteBonusStateStore(conn)
    store.create_table()
    key = bonus_announcements._BonusKey(contest_id=1, sport="NBA", normalized_player_name="a b", bonus_code="DD")

    store.ensure_row(key, MOMENT)
    stamps = [conn.execute("SELECT updated_at FROM bonus_announcements").fetchone()]
    later = MOMENT + datetime.timedelta(hours=1)
    assert store.compare_and_set(key, 0, 1, later)
    stamps.append(conn.execute("SELECT updated_at FROM bonus_announcements").fetchone())

    assert stamps == [(LOCAL_NOW,), ("2026-12-14 22:00:00",)]
