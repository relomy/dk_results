"""The next-upcoming-contest reads: a contest that has not started at ``NOW``."""

from persistence.builders import NOW

from dk_results.persistence.contestdatabase import ContestDatabase

# Not started yet at NOW.
_FAR_FUTURE = "2099-01-01 00:00:00"


def test_get_next_upcoming_contest_returns_row(contest_db):
    future = _FAR_FUTURE
    insert_sql = (
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, "
        "total_prizes, entries, entry_fee, entry_count, max_entry_count, completed) "
        "VALUES (1, 'NBA', 'Contest', ?, 10, 0, 0, 25, 0, 1, 0)"
    )
    contest_db.conn.execute(
        insert_sql,
        (future,),
    )
    contest_db.conn.commit()

    row = contest_db.get_next_upcoming_contest("NBA", now=NOW)
    assert row[0] == 1


def test_get_next_upcoming_contest_any_returns_row(contest_db):
    future = _FAR_FUTURE
    insert_sql = (
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, "
        "total_prizes, entries, entry_fee, entry_count, max_entry_count, completed) "
        "VALUES (2, 'NBA', 'Contest', ?, 11, 0, 0, 25, 0, 1, 0)"
    )
    contest_db.conn.execute(
        insert_sql,
        (future,),
    )
    contest_db.conn.commit()

    row = contest_db.get_next_upcoming_contest_any("NBA", now=NOW)
    assert row[0] == 2


def test_get_next_upcoming_contest_sqlite_error(monkeypatch, boom_conn):
    db = ContestDatabase(":memory:")
    original_conn = db.conn

    try:
        db.conn = boom_conn
        assert db.get_next_upcoming_contest("NBA", now=NOW) is None
    finally:
        original_conn.close()


def test_get_next_upcoming_contest_any_sqlite_error(monkeypatch, boom_conn):
    db = ContestDatabase(":memory:")
    original_conn = db.conn

    try:
        db.conn = boom_conn
        assert db.get_next_upcoming_contest_any("NBA", now=NOW) is None
    finally:
        original_conn.close()
