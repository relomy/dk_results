"""The VIP scan marks the contest the alerts and `!upcoming` pick, and leaves started ones alone."""

import pytest
from notifications.test_vip_scan import (
    VIPS,
    Entrants,
    Timed,
    TodayUnreadable,
    _add,
    _at,
    _page,
    _scan,
    db,
    eastern,
    store,
)

from dk_results.domain.sport import NBASport
from dk_results.notifications.vip_scan import VipScanner, pick_upcoming_contest

__all__ = ["db", "eastern", "store"]


def _marked(db) -> list[int]:
    return [row[0] for row in db.conn.execute("SELECT dk_id FROM contests WHERE vip_followed ORDER BY dk_id")]


def _picked(db, store, now) -> int:
    row = pick_upcoming_contest(db, store, NBASport, now)
    assert row is not None
    return row[0]


def test_the_pick_with_a_vip_is_marked(db, store):
    _add(db, 1)
    _add(db, 2, fee=2)
    _scan(db, store, Entrants({2: [_page("vipone")]}), _at(12))

    assert _marked(db) == [2]
    assert _picked(db, store, _at(12)) == 2


def test_a_pick_without_a_vip_is_not_marked(db, store):
    _add(db, 1)
    _scan(db, store, Entrants(), _at(12))

    assert _marked(db) == []


def test_the_mark_moves_with_the_pick(db, store):
    _add(db, 1)
    _add(db, 2, fee=2)
    entrants = Entrants({2: [_page("vipone")]})
    _scan(db, store, entrants, _at(12))
    entrants.contests[1] = [_page("viptwo")]
    _scan(db, store, entrants, _at(13, 30))

    assert _marked(db) == [1]


def test_a_withdrawal_clears_the_mark_and_a_failed_read_does_not(db, store):
    _add(db, 1)
    entrants = Entrants({1: [_page("vipone")]})
    _scan(db, store, entrants, _at(12))

    entrants.contests[1] = [RuntimeError("boom")]
    _scan(db, store, entrants, _at(13, 30))
    assert _marked(db) == [1]

    entrants.contests[1] = [_page("x")]
    _scan(db, store, entrants, _at(15))
    assert _marked(db) == []


def test_a_started_contest_keeps_its_mark(db, store):
    _add(db, 1, start="2026-12-27 13:00:00")
    _add(db, 2)
    entrants = Entrants({1: [_page("vipone")]})
    _scan(db, store, entrants, _at(12, 30))
    entrants.contests = {2: [_page("viptwo")]}
    _scan(db, store, entrants, _at(13, 10))

    assert _marked(db) == [1, 2]


def test_a_run_out_of_time_marks_what_the_alerts_would_pick(db, store):
    _add(db, 1)
    _add(db, 2, fee=2)
    _scan(db, store, Entrants({2: [_page("vipone")]}), _at(12))
    slow = Timed({1: [_page("x")] * 5}, seconds=200)
    VipScanner(
        contest_db=db,
        results=slow,
        sport_choices={"NBA": NBASport},
        vips=VIPS,
        now=_at(13, 30),
        monotonic=lambda: slow.elapsed,
    ).run(store)

    assert _picked(db, store, _at(13, 30)) == 2
    assert _marked(db) == [2]


@pytest.mark.parametrize("vips", [VIPS, []], ids=["scanning", "scans-off"])
def test_a_day_that_cannot_be_read_leaves_the_mark(db, store, vips):
    _add(db, 1)
    _scan(db, store, Entrants({1: [_page("vipone")]}), _at(12))
    conn = db.conn
    db.conn = TodayUnreadable(conn)
    try:
        _scan(db, store, Entrants(), _at(13, 30), vips=vips)
    finally:
        db.conn = conn

    assert _marked(db) == [1]
