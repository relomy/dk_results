"""Contest resolution through ``collect_snapshot``: explicit ID with DB overrides, DK-detail fallback, live selection.

These pin today's output so the snapshot DB port refactor (relomy/dk_results#329) is proven byte-identical.
"""

import datetime

import pytest

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3 import collector
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.contest_selection import _summarize_candidates
from dk_results.services.snapshot_v3.ports import SnapshotSources
from tests.services.scenario_nfl_live_selection import _live_contest_db, _nfl_live_selection_bundle

_CONTEST_FIELDS = (
    "sport",
    "contest_id",
    "name",
    "state",
    "start_time",
    "completed_at",
    "entry_fee_cents",
    "prize_pool_cents",
    "max_entries",
    "max_entries_per_user",
    "positions_paid",
)

_CANDIDATES = [
    LiveContestCandidate(400, "NBA $25 Double Up", 25, "2026-01-04T19:00:00", 50, 0),
    LiveContestCandidate(401, "NBA $5 Double Up", 5, "2026-01-04T19:00:00", 100, 1),
]


def _collect(tmp_path, *, dk, contest_db, contest_id):
    """``collect_snapshot`` with the DraftKings and contest DB edges passed as sources."""
    sources = SnapshotSources(
        dk=dk, contest_db=contest_db, now=lambda: datetime.datetime.now(datetime.UTC), salary_dir=tmp_path, vips=()
    )
    return collect_snapshot(sport="NBA", contest_id=contest_id, sources=sources)


def _contest_facts(bundle) -> dict:
    """The bundle's contest fields, by name."""
    return {name: getattr(bundle, name) for name in _CONTEST_FIELDS}


def _summarized_candidates(sport, contest_db, dk, *, contest_id=None) -> list[dict]:
    """The candidates the collector's selection step reads, summarized; the bundle does not carry them."""
    sport_cls = collector._sport_choices()[sport]
    resolved = collector._select_contest(sport_cls=sport_cls, contest_db=contest_db, contest_id=contest_id, dk=dk)
    return _summarize_candidates(resolved.candidates)


def test_explicit_id_takes_state_metadata_and_completed_at_from_the_contest_db(
    tmp_path, make_contest_db, make_dk
) -> None:
    row = ContestRow(
        dk_id=321,
        name="NBA $5 Double Up",
        draft_group=8,
        positions_paid=10,
        start_date="2026-01-04T19:00:00",
        entry_fee=5,
        entries=100,
        contest_state="COMPLETED",
        contest_completed=1,
        prize_pool=450,
        max_entries_per_user=3,
        completed_at="2026-01-05T04:00:00Z",
    )
    db = make_contest_db(by_id=row, candidates=_CANDIDATES)

    dk = make_dk()

    bundle = _collect(tmp_path, dk=dk, contest_db=db, contest_id=321)

    assert _contest_facts(bundle) == {
        "sport": "nba",
        "contest_id": "321",
        "name": "NBA $5 Double Up",
        "state": "completed",
        "start_time": "2026-01-05T00:00:00Z",
        "completed_at": "2026-01-05T04:00:00Z",
        "entry_fee_cents": 500,
        "prize_pool_cents": 45000,
        "max_entries": 100,
        "max_entries_per_user": 3,
        "positions_paid": 10,
    }
    assert dk.draftables_requests == [8]
    assert (bundle.selection_reason["criteria"], bundle.selection_reason["selected_from_candidate_count"]) == (
        {"contest_id": "321"},
        2,
    )
    # An explicit ID still reads the live candidates.
    summary = _summarized_candidates("NBA", db, dk, contest_id=321)
    assert [candidate["contest_id"] for candidate in summary] == ["400", "401"]


@pytest.mark.parametrize("db_misses", [False, True], ids=["no_db", "db_miss"])
def test_contest_detail_fallback_turns_empty_prize_pool_and_per_user_limit_into_none(
    tmp_path, make_contest_db, make_dk, db_misses
) -> None:
    detail = {
        "contestDetail": {
            "name": "FromDetail",
            "draftGroupId": 9,
            "contestStartTime": "2026-01-02T20:00:00Z",
            "entryFee": 10,
            "maximumEntries": 50,
            "payoutSummary": [{"maxPosition": 5}],
            "totalPrizePool": "",
            "prizePool": "",
            "maxEntriesPerUser": "",
            "maxEntryCount": "",
            "contestStatus": "Live",
            "isCompleted": False,
        }
    }
    db = make_contest_db(by_id=None) if db_misses else None

    dk = make_dk(detail=detail)

    bundle = _collect(tmp_path, dk=dk, contest_db=db, contest_id=999)

    assert _contest_facts(bundle) == {
        "sport": "nba",
        "contest_id": "999",
        "name": "FromDetail",
        "state": "live",
        "start_time": "2026-01-02T20:00:00Z",
        "completed_at": None,
        "entry_fee_cents": 1000,
        "prize_pool_cents": None,
        "max_entries": 50,
        "max_entries_per_user": None,
        "positions_paid": 5,
    }
    assert dk.draftables_requests == [9]
    assert bundle.selection_reason["criteria"] == {"contest_id": "999"}
    assert bundle.selection_reason["selected_from_candidate_count"] == 0


def test_live_selection_picks_the_first_candidate_and_reads_the_candidates_in_selection_order(make_dk) -> None:
    """The ``nfl_live_selection`` golden carries no candidate summary, so the read's order is pinned here."""
    bundle = _nfl_live_selection_bundle()

    assert bundle.contest_id == "300600"
    assert bundle.selection_reason["mode"] == "primary_live"
    assert bundle.selection_reason["selected_from_candidate_count"] == 5
    # Ties on fee and entries keep the read's start_date desc, dk_id desc order, so the selected contest leads.
    summary = _summarized_candidates("NFL", _live_contest_db(), make_dk())
    assert [candidate["contest_id"] for candidate in summary] == ["300600", "300598", "300590", "300620", "300630"]
    assert summary[0] == {
        "contest_id": "300600",
        "name": "NFL $50 Double Up [Single Entry]",
        "entry_fee": 50,
        "entries": 20,
        "start_time_utc": "2026-10-04T17:00:00Z",
        "selection_priority": 0,
    }
