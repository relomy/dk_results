"""Contest resolution through ``collect_snapshot``: explicit ID with DB overrides, DK-detail fallback, live selection.

These pin today's output so the snapshot DB port refactor (relomy/dk_results#329) is proven byte-identical.
"""

from types import SimpleNamespace

import pytest

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3 import collector
from tests.services.scenario_nfl_live_selection import _nfl_live_selection_bundle

_CANDIDATES = [
    LiveContestCandidate(400, "NBA $25 Double Up", 25, "2026-01-04T19:00:00", 50, 0),
    LiveContestCandidate(401, "NBA $5 Double Up", 5, "2026-01-04T19:00:00", 100, 1),
]


def _collect(monkeypatch, tmp_path, *, dk, contest_db, contest_id):
    """``collect_snapshot`` with the DraftKings and contest DB edges injected and standings parsing stubbed."""
    monkeypatch.setattr(collector, "SALARY_DIR", str(tmp_path))
    results = SimpleNamespace(
        vip_list=[],
        players={},
        users=[],
        non_cashing_users=0,
        non_cashing_avg_pmr=None,
        min_rank=0,
        min_cash_pts=0.0,
        non_cashing_players={},
    )
    monkeypatch.setattr(collector, "load_vips", list)
    monkeypatch.setattr(collector, "parse_contest_standings", lambda *a, **k: results)
    monkeypatch.setattr(collector, "fetch_vip_lineups", lambda *a, **k: [])
    real_collect = collector._collect_source_snapshot
    monkeypatch.setattr(
        collector, "_collect_source_snapshot", lambda **kwargs: real_collect(dk=dk, contest_db=contest_db, **kwargs)
    )
    return collector.collect_snapshot(sport="NBA", contest_id=contest_id).bundle


def test_explicit_id_takes_state_metadata_and_completed_at_from_the_contest_db(
    monkeypatch, tmp_path, make_contest_db, make_dk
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

    bundle = _collect(monkeypatch, tmp_path, dk=make_dk(), contest_db=db, contest_id=321)

    assert bundle["contest"] == {
        "contest_id": 321,
        "name": "NBA $5 Double Up",
        "sport": "nba",
        "draft_group": 8,
        "start_time_utc": "2026-01-05T00:00:00Z",
        "is_primary": True,
        "contest_type": "classic",
        "state": "completed",
        "completed_at": "2026-01-05T04:00:00Z",
        "entry_fee": 5,
        "currency": "USD",
        "entries": 100,
        "max_entries": 100,
        "max_entries_per_user": 3,
        "prize_pool": 450,
        "positions_paid": 10,
    }
    assert bundle["selected_contest_id"] == 321
    assert (bundle["selection_reason"]["criteria"], bundle["selection_reason"]["selected_from_candidate_count"]) == (
        {"contest_id": "321"},
        2,
    )
    # An explicit ID still reads and summarizes the live candidates.
    assert [candidate["contest_id"] for candidate in bundle["candidates"]] == ["400", "401"]


@pytest.mark.parametrize("db_misses", [False, True], ids=["no_db", "db_miss"])
def test_contest_detail_fallback_turns_empty_prize_pool_and_per_user_limit_into_none(
    monkeypatch, tmp_path, make_contest_db, make_dk, db_misses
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

    bundle = _collect(monkeypatch, tmp_path, dk=make_dk(detail=detail), contest_db=db, contest_id=999)

    assert bundle["contest"] == {
        "contest_id": 999,
        "name": "FromDetail",
        "sport": "nba",
        "draft_group": 9,
        "start_time_utc": "2026-01-02T20:00:00Z",
        "is_primary": True,
        "contest_type": "classic",
        "state": "live",
        "entry_fee": 10,
        "currency": "USD",
        "entries": 50,
        "max_entries": 50,
        "max_entries_per_user": None,
        "prize_pool": None,
        "positions_paid": 5,
    }
    assert bundle["selection_reason"]["criteria"] == {"contest_id": "999"}
    assert bundle["candidates"] == []


def test_live_selection_picks_the_first_candidate_and_summarizes_the_candidates_in_selection_order() -> None:
    """The ``nfl_live_selection`` golden carries no candidate summary, so its order is pinned here."""
    bundle = _nfl_live_selection_bundle()

    assert bundle["selected_contest_id"] == 300600
    assert bundle["selection_reason"]["mode"] == "primary_live"
    assert bundle["selection_reason"]["selected_from_candidate_count"] == 5
    # Ties on fee and entries keep the read's start_date desc, dk_id desc order, so the selected contest leads.
    assert [candidate["contest_id"] for candidate in bundle["candidates"]] == [
        "300600",
        "300598",
        "300590",
        "300620",
        "300630",
    ]
    assert bundle["candidates"][0] == {
        "contest_id": "300600",
        "name": "NFL $50 Double Up [Single Entry]",
        "entry_fee": 50,
        "entries": 20,
        "start_time_utc": "2026-10-04T17:00:00Z",
        "selection_priority": 0,
    }
