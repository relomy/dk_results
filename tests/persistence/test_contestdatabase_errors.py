"""How ContestDatabase reads and writes fail."""

import datetime
import logging
import sqlite3

import pytest
from persistence.builders import NOW
from persistence.builders import T0 as _T0

from dk_results.persistence.contestdatabase import ContestDatabase


def test_get_live_contest_sqlite_error(monkeypatch, boom_conn):
    db = ContestDatabase(":memory:")
    original_conn = db.conn

    try:
        db.conn = boom_conn
        assert db.get_live_contest("NBA", now=NOW) is None
    finally:
        original_conn.close()


def test_get_live_contests_sqlite_error(monkeypatch, boom_conn):
    db = ContestDatabase(":memory:")
    original_conn = db.conn

    try:
        db.conn = boom_conn
        assert db.get_live_contests(now=NOW) == []
    finally:
        original_conn.close()


def test_update_contest_handles_error(caplog, boom_conn):
    db = ContestDatabase.from_connection(boom_conn)
    with caplog.at_level(logging.ERROR):
        db.update_contest(1, positions_paid=1, status="LIVE", completed=0, now=_T0)
    assert any("update_contest" in rec.message for rec in caplog.records)


_GUARDED_ON_ERROR = {
    "get_standings_cash_snapshot": (lambda db: db.get_standings_cash_snapshot(1), None, False),
    "persist_standings_cash_snapshot": (lambda db: db.persist_standings_cash_snapshot(1, 1, 1.0, []), None, True),
}


@pytest.mark.parametrize("method", list(_GUARDED_ON_ERROR))
def test_guarded_methods_return_their_default_and_roll_back_only_when_asked(method, boom_conn):
    call, default, rolls_back = _GUARDED_ON_ERROR[method]

    assert call(ContestDatabase.from_connection(boom_conn)) == default
    assert boom_conn.rolled_back is rolls_back
    assert getattr(ContestDatabase, method).__name__ == method


_SQLITE_ERROR_CALLS = {
    "get_live_contest": lambda db: db.get_live_contest("NBA", now=NOW),
    "get_live_contests": lambda db: db.get_live_contests(["NBA"], now=NOW),
    "get_next_upcoming_contest": lambda db: db.get_next_upcoming_contest("NBA", now=NOW),
    "get_next_upcoming_contest_any": lambda db: db.get_next_upcoming_contest_any("NBA", now=NOW),
    "get_incomplete_contests": lambda db: db.get_incomplete_contests(now=NOW),
    "update_contest": lambda db: db.update_contest(1, positions_paid=1, status="LIVE", completed=0, now=_T0),
    "get_contest_by_id": lambda db: db.get_contest_by_id(1),
    "get_live_contest_candidates": lambda db: db.get_live_contest_candidates("NBA", now=NOW),
    "get_standings_cash_snapshot": lambda db: db.get_standings_cash_snapshot(1),
}


@pytest.mark.parametrize("method", list(_SQLITE_ERROR_CALLS))
def test_sqlite_errors_are_logged_once_with_a_traceback(method, caplog, boom_conn):
    db = ContestDatabase.from_connection(boom_conn)
    with caplog.at_level(logging.ERROR):
        _SQLITE_ERROR_CALLS[method](db)

    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert len(errors) == 1
    # get_live_contests delegates per sport, so the failing inner call is the one that logs.
    logged_by = {"get_live_contests": "get_live_contest()"}.get(method, method)
    assert logged_by in errors[0].getMessage()
    assert errors[0].exc_info is not None
    assert errors[0].exc_info[0] is sqlite3.Error


def test_update_contest_rejects_naive_now(contest_db):
    with pytest.raises(ValueError, match="completed_at moments must be timezone-aware"):
        contest_db.update_contest(
            1, positions_paid=1, status="COMPLETED", completed=1, now=datetime.datetime(2026, 10, 5, 4, 0)
        )


def test_get_recently_completed_contest_rejects_naive_now(contest_db):
    with pytest.raises(ValueError, match="completed_at moments must be timezone-aware"):
        contest_db.get_recently_completed_contest("NBA", entry_fee=5, now=datetime.datetime(2026, 10, 5, 4, 0))
