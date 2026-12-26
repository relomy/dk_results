"""The next-upcoming-contest reads: a contest that has not started at ``NOW``."""

from persistence.builders import NOW, insert_contest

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


def test_get_next_upcoming_contest_skips_an_earlier_contest_outside_the_keyword(contest_db):
    insert_contest(contest_db, dk_id=3, name="Main", start_date=_FAR_FUTURE)
    insert_contest(contest_db, dk_id=4, name="Double Up", start_date="2099-01-02 00:00:00")

    row = contest_db.get_next_upcoming_contest("NBA", keyword="Double%", now=NOW)

    assert row == (4, "Double Up", 1, None, "2099-01-02 00:00:00")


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
