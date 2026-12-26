"""Completed contests, the completion window and reads by ID."""

import datetime

import pytest
from persistence.builders import T0 as _T0
from persistence.builders import complete_contest as _complete
from persistence.builders import insert_contest

from dk_results.persistence.contestdatabase import ContestRow


def test_completed_contest_is_selected_inside_the_window(contest_db):
    insert_contest(contest_db, dk_id=1, name="Main", start_date="2024-01-01 00:00:00")
    _complete(contest_db, 1, _T0)

    row = contest_db.get_recently_completed_contest("NBA", now=_T0 + datetime.timedelta(hours=17))

    assert row is not None
    assert row[0] == 1


def test_completed_contest_leaves_the_window_after_eighteen_hours(contest_db):
    insert_contest(contest_db, dk_id=1)
    _complete(contest_db, 1, _T0)

    assert contest_db.get_recently_completed_contest("NBA", now=_T0 + datetime.timedelta(hours=19)) is None


def test_completed_stamp_is_written_once_and_survives_repeated_updates(contest_db):
    insert_contest(contest_db, dk_id=1)
    _complete(contest_db, 1, _T0)
    _complete(contest_db, 1, _T0 + datetime.timedelta(hours=10))

    # A moved stamp (T0+10h) would still be inside the window at T0+19h.
    assert contest_db.get_recently_completed_contest("NBA", now=_T0 + datetime.timedelta(hours=19)) is None
    assert contest_db.get_recently_completed_contest("NBA", now=_T0 + datetime.timedelta(hours=1)) is not None


def test_cancelled_contest_is_never_selected_as_completed(contest_db):
    insert_contest(contest_db, dk_id=1)
    _complete(contest_db, 1, _T0, status="CANCELLED")

    assert contest_db.get_recently_completed_contest("NBA", now=_T0) is None


def test_contest_completed_before_the_column_existed_is_never_selected(contest_db):
    insert_contest(contest_db, dk_id=1, completed=1, status="COMPLETED")

    assert contest_db.get_recently_completed_contest("NBA", now=_T0) is None


def test_non_completed_status_does_not_stamp(contest_db):
    insert_contest(contest_db, dk_id=1)
    contest_db.update_contest(1, positions_paid=1, status="LIVE", completed=0, now=_T0)

    assert contest_db.get_recently_completed_contest("NBA", now=_T0) is None


def test_recently_completed_prefers_entry_fee_at_or_above_minimum(contest_db):
    insert_contest(contest_db, dk_id=1, entry_fee=10, entries=900)
    insert_contest(contest_db, dk_id=2, entry_fee=30, entries=100)
    _complete(contest_db, 1, _T0)
    _complete(contest_db, 2, _T0)

    row = contest_db.get_recently_completed_contest("NBA", entry_fee=25, now=_T0)

    assert row is not None
    assert row[0] == 2


def test_recently_completed_falls_back_below_minimum_and_orders_by_entries(contest_db):
    insert_contest(contest_db, dk_id=1, entry_fee=10, entries=100)
    insert_contest(contest_db, dk_id=2, entry_fee=10, entries=500)
    _complete(contest_db, 1, _T0)
    _complete(contest_db, 2, _T0)

    row = contest_db.get_recently_completed_contest("NBA", entry_fee=25, now=_T0)

    assert row is not None
    assert row[0] == 2


def test_recently_completed_is_per_sport_and_honours_keyword(contest_db):
    insert_contest(contest_db, dk_id=1, sport="NBA", name="Double Up")
    insert_contest(contest_db, dk_id=2, sport="NFL", name="Double Up")
    _complete(contest_db, 1, _T0)
    _complete(contest_db, 2, _T0)

    nfl = contest_db.get_recently_completed_contest("NFL", now=_T0)
    assert nfl is not None
    assert nfl[0] == 2
    assert contest_db.get_recently_completed_contest("NBA", keyword="%Nope%", now=_T0) is None


def test_recently_completed_returns_live_row_shape(contest_db):
    insert_contest(contest_db, dk_id=1, name="Main", draft_group=77, start_date="2024-01-01 00:00:00")
    _complete(contest_db, 1, _T0)

    assert contest_db.get_recently_completed_contest("NBA", now=_T0) == (
        1,
        "Main",
        77,
        10,
        "2024-01-01 00:00:00",
    )


def test_get_contest_by_id_returns_the_full_row_with_state_metadata_and_completed_at(contest_db):
    insert_contest(contest_db, dk_id=55, entry_fee=5, entries=123, total_prizes=450, max_entry_count=3)
    _complete(contest_db, 55, _T0)

    assert contest_db.get_contest_by_id(55) == ContestRow(
        dk_id=55,
        name="Contest",
        draft_group=1,
        positions_paid=10,
        start_date="2024-01-01 00:00:00",
        entry_fee=5,
        entries=123,
        contest_state="COMPLETED",
        contest_completed=1,
        prize_pool=450,
        max_entries_per_user=3,
        completed_at="2026-10-10T12:00:00Z",
    )


@pytest.mark.parametrize("status", ["LIVE", "CANCELLED"])
def test_get_contest_by_id_has_no_completed_at_without_a_stamp(contest_db, status):
    insert_contest(contest_db, dk_id=1)
    _complete(contest_db, 1, _T0, status=status)

    row = contest_db.get_contest_by_id(1)

    assert row is not None
    assert (row.contest_state, row.contest_completed, row.completed_at) == (status, 1, None)


def test_get_contest_by_id_is_none_for_an_unknown_contest(contest_db):
    assert contest_db.get_contest_by_id(999) is None
