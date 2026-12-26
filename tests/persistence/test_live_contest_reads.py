"""Live-contest reads."""

import datetime
import logging

from persistence.builders import NOW, insert_contest

from dk_results.persistence.contestdatabase import LiveContestCandidate


def test_get_live_contest_prefers_entry_fee_at_or_above_min(contest_db):
    insert_contest(contest_db, dk_id=1, entry_fee=30, entries=150)
    insert_contest(contest_db, dk_id=2, entry_fee=10, entries=500)

    row = contest_db.get_live_contest("NBA", entry_fee=25, now=NOW)

    assert row[0] == 1  # dk_id


def test_get_live_contest_falls_back_to_highest_below_min(contest_db):
    insert_contest(contest_db, dk_id=3, entry_fee=10, entries=200)
    insert_contest(contest_db, dk_id=4, entry_fee=5, entries=400)

    row = contest_db.get_live_contest("NBA", entry_fee=25, now=NOW)

    assert row[0] == 3


def test_get_live_contest_returns_none_when_no_rows(contest_db):
    assert contest_db.get_live_contest("NBA", entry_fee=25, now=NOW) is None


def test_get_live_contest_is_deterministic_on_ties(contest_db):
    base_time = datetime.datetime(2024, 1, 1, 12, 0, 0)
    insert_contest(
        contest_db,
        dk_id=5,
        entry_fee=20,
        entries=100,
        start_date=(base_time - datetime.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
    )
    insert_contest(
        contest_db,
        dk_id=6,
        entry_fee=20,
        entries=100,
        start_date=base_time.strftime("%Y-%m-%d %H:%M:%S"),
    )

    row = contest_db.get_live_contest("NBA", entry_fee=25, now=NOW)

    assert row[0] == 6


def test_get_live_contests_uses_fallback_per_sport(contest_db):
    insert_contest(contest_db, dk_id=10, sport="NBA", entry_fee=10, entries=200)
    insert_contest(contest_db, dk_id=11, sport="NFL", entry_fee=30, entries=100)

    rows = contest_db.get_live_contests(sports=["NBA", "NFL"], entry_fee=25, now=NOW)

    assert rows == [
        (10, "Contest", 1, None, "2024-01-01 00:00:00", "NBA"),
        (11, "Contest", 1, None, "2024-01-01 00:00:00", "NFL"),
    ]


def test_get_live_contests_discovers_sports_when_not_provided(contest_db):
    insert_contest(contest_db, dk_id=12, sport="NBA", entry_fee=20, entries=50)

    rows = contest_db.get_live_contests(entry_fee=25, now=NOW)

    assert rows == [
        (12, "Contest", 1, None, "2024-01-01 00:00:00", "NBA"),
    ]


def test_get_live_contest_logs_key_value(contest_db, caplog):
    insert_contest(
        contest_db,
        dk_id=190402321,
        sport="GOLF",
        name="PGA Double Up",
        entry_fee=25,
        entries=600,
        positions_paid=300,
        draft_group=146727,
        start_date="2026-05-14 06:45:00",
    )

    with caplog.at_level(logging.DEBUG, logger="dk_results.persistence.contestdatabase"):
        contest_db.get_live_contest("GOLF", 25, "%", now=NOW)

    assert any("contest_lookup" in r.getMessage() and "contest_id=" in r.getMessage() for r in caplog.records)
    assert not any(r.getMessage().startswith("returning (") for r in caplog.records)


def test_get_live_contest_candidates_returns_typed_candidates_in_selection_order(contest_db):
    insert_contest(contest_db, dk_id=101, entry_fee=10, entries=200, start_date="2024-01-01 01:00:00")
    insert_contest(contest_db, dk_id=102, entry_fee=30, entries=100, start_date="2024-01-01 01:00:00")
    insert_contest(contest_db, dk_id=103, entry_fee=30, entries=150, start_date="2024-01-01 01:00:00")
    # Ties on fee and entries fall to start_date desc, then dk_id desc.
    insert_contest(contest_db, dk_id=104, entry_fee=30, entries=100, start_date="2024-01-01 00:00:00")
    insert_contest(contest_db, dk_id=105, entry_fee=30, entries=100, start_date="2024-01-01 01:00:00")

    candidates = contest_db.get_live_contest_candidates("NBA", entry_fee=25, limit=5, now=NOW)

    def candidate(dk_id, entry_fee, start_date, entries, priority):
        return LiveContestCandidate(dk_id, "Contest", entry_fee, start_date, entries, priority)

    assert candidates == [
        candidate(103, 30, "2024-01-01 01:00:00", 150, 0),
        candidate(105, 30, "2024-01-01 01:00:00", 100, 0),
        candidate(102, 30, "2024-01-01 01:00:00", 100, 0),
        candidate(104, 30, "2024-01-01 00:00:00", 100, 0),
        candidate(101, 10, "2024-01-01 01:00:00", 200, 1),
    ]


def test_first_live_contest_candidate_is_the_live_contest(contest_db):
    insert_contest(contest_db, dk_id=1, entry_fee=10, entries=900)
    insert_contest(contest_db, dk_id=2, entry_fee=30, entries=100, start_date="2023-12-31 00:00:00")
    insert_contest(contest_db, dk_id=3, entry_fee=30, entries=100)

    first = contest_db.get_live_contest_candidates("NBA", entry_fee=25, now=NOW)[0]

    assert (first.dk_id, contest_db.get_live_contest("NBA", entry_fee=25, now=NOW)[0]) == (3, 3)
