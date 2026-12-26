"""Edge cases of ContestDatabase, pinned ahead of refactoring the class."""

import datetime
import logging

from persistence.builders import NOW, insert_contest

from dk_results.persistence.contestdatabase import ContestDatabase


def test_new_instances_remember_their_path_and_default_logger():
    opened = ContestDatabase(":memory:")
    try:
        wrapped = ContestDatabase.from_connection(opened.conn)

        assert (opened.sqlite_path, wrapped.sqlite_path) == (":memory:", "<connection>")
        assert opened.logger.name == "dk_results.persistence.contestdatabase"
        assert wrapped.logger.name == "dk_results.persistence.contestdatabase"
    finally:
        opened.close()


def test_new_instances_use_the_logger_they_are_given():
    logger = logging.getLogger("tests.contestdatabase")
    opened = ContestDatabase(":memory:", logger)
    try:
        assert opened.logger is logger
        assert ContestDatabase.from_connection(opened.conn, logger).logger is logger
    finally:
        opened.close()


def test_get_stored_draft_groups_is_the_distinct_groups_of_one_sport(contest_db):
    insert_contest(contest_db, dk_id=1, sport="NBA", draft_group=10)
    insert_contest(contest_db, dk_id=2, sport="NBA", draft_group=10)
    insert_contest(contest_db, dk_id=3, sport="NBA", draft_group=20)
    insert_contest(contest_db, dk_id=4, sport="NFL", draft_group=30)

    assert contest_db.get_stored_draft_groups("NBA") == {10, 20}
    assert contest_db.get_stored_draft_groups("GOLF") == set()


def test_sync_draft_group_start_dates_counts_every_changed_group(contest_db):
    insert_contest(contest_db, dk_id=1, draft_group=10)
    insert_contest(contest_db, dk_id=2, draft_group=20)

    new_start = datetime.datetime(2024, 1, 3, 12, 0, 0)

    assert contest_db.sync_draft_group_start_dates({10: new_start, 20: new_start}) == 2


def test_sync_draft_group_start_dates_goes_on_past_a_group_without_a_date(contest_db):
    insert_contest(contest_db, dk_id=1, draft_group=10)
    insert_contest(contest_db, dk_id=2, draft_group=20)

    updates = contest_db.sync_draft_group_start_dates({10: None, 20: datetime.datetime(2024, 1, 3, 12, 0, 0)})

    assert updates == 1


def test_sync_draft_group_start_dates_ignores_sub_second_and_format_differences(contest_db):
    insert_contest(contest_db, dk_id=1, draft_group=10, start_date="2024-01-01T00:00:00.500000")

    updates = contest_db.sync_draft_group_start_dates({10: datetime.datetime(2024, 1, 1, 0, 0, 0, 900000)})

    assert updates == 0
    assert contest_db.conn.execute("SELECT start_date FROM contests").fetchone() == ("2024-01-01T00:00:00.500000",)


def test_get_live_contest_candidates_default_minimum_entry_fee_is_25(contest_db):
    insert_contest(contest_db, dk_id=1, entry_fee=25)
    insert_contest(contest_db, dk_id=2, entry_fee=24)

    candidates = contest_db.get_live_contest_candidates("NBA", now=NOW)

    assert [(c.dk_id, c.selection_priority) for c in candidates] == [(1, 0), (2, 1)]


def test_get_live_contests_applies_the_keyword_to_each_sport(contest_db):
    insert_contest(contest_db, dk_id=1, name="Double Up", entry_fee=10)
    insert_contest(contest_db, dk_id=2, name="Main", entry_fee=30)

    rows = contest_db.get_live_contests(["NBA"], keyword="Double%", now=NOW)

    assert [row[0] for row in rows] == [1]


def test_get_recently_completed_contest_returns_none_on_a_sqlite_error(caplog, boom_conn):
    db = ContestDatabase.from_connection(boom_conn)

    with caplog.at_level(logging.ERROR):
        assert db.get_recently_completed_contest("NBA", now=NOW) is None

    assert "get_recently_completed_contest" in caplog.text
