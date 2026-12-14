"""Pin live selection: the row ``get_live_contest`` picks and the order of ``get_live_contest_candidates``.

Each contest gets ``draft_group = dk_id * 10`` and ``positions_paid = dk_id * 2`` so a returned
row shows which contest it came from in every column.
"""

import pytest
from persistence.builders import NOW, insert_contest

from dk_results.persistence.contestdatabase import LiveContestCandidate

EARLY = "2024-01-01 00:00:00"
LATE = "2024-01-01 01:00:00"
FUTURE = "2999-01-01 00:00:00"


def _insert_live(db, *contests):
    for dk_id, entry_fee, entries, start_date in contests:
        insert_contest(
            db,
            dk_id=dk_id,
            entry_fee=entry_fee,
            entries=entries,
            start_date=start_date,
            draft_group=dk_id * 10,
            positions_paid=dk_id * 2,
        )


# (contests as (dk_id, entry_fee, entries, start_date), minimum entry fee, selected dk_id, its start_date)
SELECTION_CASES = {
    "at-minimum fee beats fallback with more entries": ([(1, 25, 10, LATE), (2, 20, 900, LATE)], 25, 1, LATE),
    "preferred: higher fee first": ([(1, 40, 10, LATE), (2, 30, 900, LATE)], 25, 1, LATE),
    "preferred: more entries on equal fee": ([(1, 30, 200, LATE), (2, 30, 100, LATE)], 25, 1, LATE),
    "preferred: later start on equal fee and entries": ([(1, 30, 100, LATE), (2, 30, 100, EARLY)], 25, 1, LATE),
    "preferred: higher dk_id on full tie": ([(1, 30, 100, LATE), (2, 30, 100, LATE)], 25, 2, LATE),
    "fallback: highest fee below minimum": ([(1, 20, 10, LATE), (2, 10, 900, LATE)], 25, 1, LATE),
    "fallback: more entries on equal fee": ([(1, 20, 200, LATE), (2, 20, 100, LATE)], 25, 1, LATE),
    "fallback: later start on equal fee and entries": ([(1, 20, 100, LATE), (2, 20, 100, EARLY)], 25, 1, LATE),
    "fallback: higher dk_id on full tie": ([(1, 20, 100, EARLY), (2, 20, 100, EARLY)], 25, 2, EARLY),
}


@pytest.mark.parametrize(
    ("contests", "minimum", "selected", "start_date"), SELECTION_CASES.values(), ids=SELECTION_CASES.keys()
)
def test_get_live_contest_selects_row_with_its_columns(contest_db, contests, minimum, selected, start_date):
    _insert_live(contest_db, *contests)

    row = contest_db.get_live_contest("NBA", entry_fee=minimum, now=NOW)

    assert row == (selected, "Contest", selected * 10, selected * 2, start_date)


@pytest.mark.parametrize(
    ("contests", "minimum", "selected", "start_date"), SELECTION_CASES.values(), ids=SELECTION_CASES.keys()
)
def test_first_live_candidate_is_the_selected_contest(contest_db, contests, minimum, selected, start_date):
    _insert_live(contest_db, *contests)

    first = contest_db.get_live_contest_candidates("NBA", entry_fee=minimum, now=NOW)[0]

    assert (first.dk_id, first.start_date) == (selected, start_date)


@pytest.fixture
def mixed_db(contest_db):
    _insert_live(
        contest_db,
        (1, 25, 100, LATE),
        (2, 25, 100, LATE),
        (3, 25, 100, EARLY),
        (4, 25, 200, EARLY),
        (5, 50, 10, EARLY),
        (6, 10, 900, EARLY),
        (7, 10, 900, LATE),
        (8, 5, 5000, LATE),
    )
    return contest_db


def test_get_live_contest_candidates_orders_preferred_then_fallback(mixed_db):
    candidates = mixed_db.get_live_contest_candidates("NBA", entry_fee=25, limit=10, now=NOW)

    assert candidates == [
        LiveContestCandidate(5, "Contest", 50, EARLY, 10, 0),
        LiveContestCandidate(4, "Contest", 25, EARLY, 200, 0),
        LiveContestCandidate(2, "Contest", 25, LATE, 100, 0),
        LiveContestCandidate(1, "Contest", 25, LATE, 100, 0),
        LiveContestCandidate(3, "Contest", 25, EARLY, 100, 0),
        LiveContestCandidate(7, "Contest", 10, LATE, 900, 1),
        LiveContestCandidate(6, "Contest", 10, EARLY, 900, 1),
        LiveContestCandidate(8, "Contest", 5, LATE, 5000, 1),
    ]


def test_get_live_contest_candidates_all_fallback_keeps_order(mixed_db):
    candidates = mixed_db.get_live_contest_candidates("NBA", entry_fee=100, limit=10, now=NOW)

    assert [(c.dk_id, c.selection_priority) for c in candidates] == [
        (5, 1),
        (4, 1),
        (2, 1),
        (1, 1),
        (3, 1),
        (7, 1),
        (6, 1),
        (8, 1),
    ]


def test_get_live_contest_candidates_stops_at_limit(mixed_db):
    candidates = mixed_db.get_live_contest_candidates("NBA", entry_fee=25, limit=3, now=NOW)

    assert [c.dk_id for c in candidates] == [5, 4, 2]


def test_get_live_contest_candidates_default_limit_is_five(mixed_db):
    candidates = mixed_db.get_live_contest_candidates("NBA", entry_fee=25, now=NOW)

    assert [c.dk_id for c in candidates] == [5, 4, 2, 1, 3]


def test_live_reads_skip_other_sport_name_completed_and_future_contests(contest_db):
    insert_contest(contest_db, dk_id=20, sport="NFL", entry_fee=100)
    insert_contest(contest_db, dk_id=21, name="Satellite", entry_fee=100)
    insert_contest(contest_db, dk_id=22, entry_fee=100, completed=1)
    insert_contest(contest_db, dk_id=23, entry_fee=100, start_date=FUTURE)

    assert contest_db.get_live_contest("NBA", entry_fee=25, keyword="Con%", now=NOW) is None
    assert contest_db.get_live_contest_candidates("NBA", entry_fee=25, keyword="Con%", now=NOW) == []


def test_live_reads_match_name_keyword(contest_db):
    insert_contest(contest_db, dk_id=30, name="NBA Double Up", entry_fee=10)
    insert_contest(contest_db, dk_id=31, name="NBA Satellite", entry_fee=100)

    row = contest_db.get_live_contest("NBA", entry_fee=25, keyword="%Double Up%", now=NOW)
    candidates = contest_db.get_live_contest_candidates("NBA", entry_fee=25, keyword="%Double Up%", now=NOW)

    assert (row[0], [c.dk_id for c in candidates]) == (30, [30])
