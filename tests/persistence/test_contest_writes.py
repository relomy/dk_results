"""Inserting, comparing, rescheduling and updating contest rows."""

import datetime

from persistence.builders import NOW, insert_contest
from persistence.builders import T0 as _T0

from dk_results.domain.contest import Contest
from dk_results.persistence.contestdatabase import ContestDatabase

# Not started yet at NOW.
_FAR_FUTURE = "2099-01-01 00:00:00"


def test_sync_draft_group_start_dates_updates_only_changed_groups(contest_db):
    insert_contest(contest_db, dk_id=1, draft_group=10, start_date="2024-01-01 00:00:00")
    insert_contest(contest_db, dk_id=2, draft_group=10, start_date="2024-01-01 00:00:00")
    insert_contest(contest_db, dk_id=3, draft_group=20, start_date="2024-01-02 00:00:00")

    updates = contest_db.sync_draft_group_start_dates(
        {
            10: datetime.datetime(2024, 1, 1, 0, 0, 0),
            20: datetime.datetime(2024, 1, 3, 12, 0, 0),
        }
    )

    assert updates == 1

    rows = list(contest_db.conn.execute("SELECT dk_id, start_date FROM contests ORDER BY dk_id"))
    assert rows == [
        (1, "2024-01-01 00:00:00"),
        (2, "2024-01-01 00:00:00"),
        (3, "2024-01-03 12:00:00"),
    ]


def _contest_payload(dk_id: int):
    return {
        "sd": "1700000000000",
        "n": "Contest",
        "id": dk_id,
        "dg": 1,
        "po": 0,
        "m": 0,
        "a": 5,
        "ec": 0,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }


def test_compare_contests_empty_returns(contest_db):
    assert contest_db.compare_contests([]) == []


def test_compare_contests_filters_existing(contest_db):
    contest = Contest.from_lobby(_contest_payload(101), "NBA")
    contest_db.insert_contests([contest])

    contests = [
        Contest.from_lobby(_contest_payload(101), "NBA"),
        Contest.from_lobby(_contest_payload(202), "NBA"),
    ]
    assert contest_db.compare_contests(contests) == [202]


def test_insert_contests_writes_rows(contest_db):
    contests = [Contest.from_lobby(_contest_payload(303), "NBA")]
    contest_db.insert_contests(contests)
    rows = list(contest_db.conn.execute("SELECT dk_id, start_date FROM contests"))
    expected_start = datetime.datetime.fromtimestamp(1700000000).strftime("%Y-%m-%d %H:%M:%S")
    assert rows == [(303, expected_start)]


def test_sync_draft_group_start_dates_empty_input(contest_db):
    assert contest_db.sync_draft_group_start_dates({}) == 0


def test_sync_draft_group_start_dates_no_rows(contest_db):
    updates = contest_db.sync_draft_group_start_dates({10: datetime.datetime(2026, 12, 14, 12, 0)})
    assert updates == 0


def test_sync_draft_group_start_dates_skips_none(contest_db):
    insert_contest(
        contest_db,
        dk_id=1,
        draft_group=10,
        start_date="2024-01-01 00:00:00",
    )

    updates = contest_db.sync_draft_group_start_dates({10: None})

    assert updates == 0
    row = contest_db.conn.execute("SELECT start_date FROM contests WHERE dk_id=1").fetchone()
    assert row == ("2024-01-01 00:00:00",)


def test_sync_draft_group_start_dates_handles_invalid_existing_date(contest_db):
    insert_sql = (
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, "
        "total_prizes, entries, entry_fee, entry_count, max_entry_count, completed) "
        "VALUES (1, 'NBA', 'Contest', 'bad-date', 10, 0, 0, 5, 0, 1, 0)"
    )
    contest_db.conn.execute(insert_sql)
    contest_db.conn.commit()

    updates = contest_db.sync_draft_group_start_dates({10: datetime.datetime(2024, 1, 2, 0, 0, 0)})

    assert updates == 1


def test_get_incomplete_contests_returns_started_and_pending(contest_db):
    past = "2024-01-01 00:00:00"
    future = _FAR_FUTURE
    # started + not completed → included
    insert_contest(contest_db, dk_id=1, start_date=past, completed=0, positions_paid=None, status="UPCOMING")
    # started + completed but positions_paid NULL → included
    insert_contest(contest_db, dk_id=2, start_date=past, completed=1, positions_paid=None, status="COMPLETED")
    # started + completed + positions_paid set → excluded
    insert_contest(contest_db, dk_id=3, start_date=past, completed=1, positions_paid=10, status="COMPLETED")
    # not started yet → excluded
    insert_contest(contest_db, dk_id=4, start_date=future, completed=0, positions_paid=None, status="UPCOMING")

    rows = contest_db.get_incomplete_contests(now=NOW)
    ids = sorted(r[0] for r in rows)
    assert ids == [1, 2]
    # tuple shape: (dk_id, draft_group, entries, positions_paid, status, completed, name, start_date, sport)
    row1 = next(r for r in rows if r[0] == 1)
    assert (row1[4], row1[8]) == ("UPCOMING", "NBA")


def test_get_incomplete_contests_error_returns_none(boom_conn):
    db = ContestDatabase.from_connection(boom_conn)
    assert db.get_incomplete_contests(now=NOW) is None


def test_update_contest_writes_fields(contest_db):
    insert_contest(contest_db, dk_id=1, positions_paid=None, status="LIVE", completed=0)

    contest_db.update_contest(1, positions_paid=42, status="COMPLETED", completed=1, now=_T0)

    row = contest_db.get_contest_by_id(1)
    assert row is not None
    assert (row.positions_paid, row.contest_state, row.contest_completed) == (42, "COMPLETED", 1)
