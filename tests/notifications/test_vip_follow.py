"""The VIP scan marks the contest the alerts and `!upcoming` pick, and leaves started ones alone."""

import pytest

from dk_results.domain.sport import NBASport
from dk_results.notifications.vip_scan import pick_upcoming_contest

pytestmark = pytest.mark.usefixtures("eastern")


def _marked(db) -> list[int]:
    return [row[0] for row in db.conn.execute("SELECT dk_id FROM contests WHERE vip_followed ORDER BY dk_id")]


def _picked(db, store, now) -> int:
    row = pick_upcoming_contest(db, store, NBASport, now)
    assert row is not None
    return row[0]


def test_the_pick_with_a_vip_is_marked(db, store, at, add_contest, scan, make_entrants):
    add_contest(1)
    add_contest(2, fee=2)
    scan(make_entrants({2: [("vipone",)]}), at(12))

    assert _marked(db) == [2]
    assert _picked(db, store, at(12)) == 2


def test_a_pick_without_a_vip_is_not_marked(db, store, at, add_contest, scan, make_entrants):
    add_contest(1)
    scan(make_entrants(), at(12))

    assert _marked(db) == []


def test_the_mark_moves_with_the_pick(db, store, at, add_contest, scan, make_entrants):
    add_contest(1)
    add_contest(2, fee=2)
    entrants = make_entrants({2: [("vipone",)]})
    scan(entrants, at(12))
    entrants.contests[1] = [("viptwo",)]
    scan(entrants, at(13, 30))

    assert _marked(db) == [1]


def test_a_withdrawal_clears_the_mark_and_a_failed_read_does_not(db, store, at, add_contest, scan, make_entrants):
    add_contest(1)
    entrants = make_entrants({1: [("vipone",)]})
    scan(entrants, at(12))

    entrants.contests[1] = [RuntimeError("boom")]
    scan(entrants, at(13, 30))
    assert _marked(db) == [1]

    entrants.contests[1] = [("x",)]
    scan(entrants, at(15))
    assert _marked(db) == []


def test_a_started_contest_keeps_its_mark(db, store, at, add_contest, scan, make_entrants):
    add_contest(1, start="2026-12-27 13:00:00")
    add_contest(2)
    entrants = make_entrants({1: [("vipone",)]})
    scan(entrants, at(12, 30))
    entrants.contests = {2: [("viptwo",)]}
    scan(entrants, at(13, 10))

    assert _marked(db) == [1, 2]


def test_a_run_out_of_time_marks_what_the_alerts_would_pick(db, store, at, add_contest, scan, make_entrants):
    add_contest(1)
    add_contest(2, fee=2)
    scan(make_entrants({2: [("vipone",)]}), at(12))
    slow = make_entrants({1: [("x",)] * 5}, seconds=200)
    scan(slow, at(13, 30), monotonic=lambda: slow.elapsed)

    assert _picked(db, store, at(13, 30)) == 2
    assert _marked(db) == [2]


@pytest.mark.parametrize("vips", [["VipOne"], []], ids=["scanning", "scans-off"])
def test_a_day_that_cannot_be_read_leaves_the_mark(
    db, store, vips, at, add_contest, scan, today_unreadable, make_entrants
):
    add_contest(1)
    scan(make_entrants({1: [("vipone",)]}), at(12))
    conn = db.conn
    db.conn = today_unreadable(conn)
    try:
        scan(make_entrants(), at(13, 30), vips=vips)
    finally:
        db.conn = conn

    assert _marked(db) == [1]
