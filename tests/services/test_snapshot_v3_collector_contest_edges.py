"""Contest edges through the collector seam: candidates, state, DK detail fallback, payouts, own DB."""

import sqlite3
from dataclasses import replace
from types import SimpleNamespace

import pytest

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3 import collector

_ROW = ContestRow(
    dk_id=321, name="C", draft_group=8, positions_paid=10, start_date="2026-01-04", entry_fee=5, entries=100
)


def _collect(monkeypatch, tmp_path, make_dk, *, contest_db, dk=None, contest_id=321):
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
    dk = dk or make_dk(standings_rows=[["header"], ["row"]], leaderboard={})
    return collector._collect_source_snapshot(sport="NBA", contest_id=contest_id, dk=dk, contest_db=contest_db)


def test_primary_live_selection_summarizes_the_top_candidates_in_selection_order(
    monkeypatch, tmp_path, make_contest_db, make_dk
) -> None:
    # The candidates read's order: priority, fee desc, entries desc, start_date desc (NULL last), dk_id desc.
    candidates = [
        LiveContestCandidate(4, "prio-0-big-fee", 20, "2026-01-04T12:00:00", 10, 0),
        LiveContestCandidate(3, "prio-0-many", 5, "2026-01-04T12:00:00", 500, 0),
        LiveContestCandidate(5, "prio-0-small", 5, "2026-01-04T12:00:00", 10, 0),
        LiveContestCandidate(2, "tie-a", 5, None, 10, 0),
        LiveContestCandidate(7, "fee-high", 50, "2026-01-04T12:00:00", 1, 1),
        LiveContestCandidate(6, "fee-low", 1, "2026-01-04T12:00:00", 900, 1),
    ]
    db = make_contest_db(by_id=_ROW, candidates=candidates)

    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=db, contest_id=None)

    # prio-0-small and tie-a tie on priority, fee and entries; the read's order stands, not dk_id.
    assert [c["name"] for c in raw["candidates"]] == [
        "prio-0-big-fee",
        "prio-0-many",
        "prio-0-small",
        "tie-a",
        "fee-high",
    ]
    assert raw["candidates"][0] == {
        "contest_id": "4",
        "name": "prio-0-big-fee",
        "entry_fee": 20,
        "entries": 10,
        "start_time_utc": "2026-01-04T17:00:00Z",
        "selection_priority": 0,
    }
    reason = raw["selection"]["reason"]
    assert reason["mode"] == "primary_live"
    assert reason["criteria"]["sport"] == "NBA"
    assert reason["criteria"]["keyword"] == collector._sport_choices()["NBA"].keyword
    assert reason["selected_from_candidate_count"] == 6


def test_explicit_id_selection_reason_names_only_the_contest_id(
    monkeypatch, tmp_path, make_contest_db, make_dk
) -> None:
    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=make_contest_db(by_id=_ROW))

    assert raw["selection"]["reason"]["mode"] == "explicit_id"
    assert raw["selection"]["reason"]["criteria"] == {"contest_id": "321"}
    assert raw["candidates"] == []


@pytest.mark.parametrize(
    ("db_state", "expected"),
    [
        (("In Progress", 0), "live"),
        (("started", 0), "live"),
        (("Final", 0), "completed"),
        (("anything", "true"), "completed"),
        (("Canceled", 0), "cancelled"),
        (("open", 0), "upcoming"),
        (("Scheduled", 0), "upcoming"),
        (("mystery", 0), None),
        ((None, 0), None),
        (("  ", None), None),
    ],
)
def test_contest_state_is_normalized_from_the_db_row(
    monkeypatch, tmp_path, make_contest_db, make_dk, db_state, expected
) -> None:
    status, completed = db_state
    row = replace(_ROW, contest_state=status, contest_completed=completed)

    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=make_contest_db(by_id=row))

    assert raw["contest"]["state"] == expected


def test_primary_live_selection_raises_without_a_db(monkeypatch, tmp_path, make_dk) -> None:
    def _unavailable():
        raise RuntimeError("DFS_STATE_DIR is not set")

    monkeypatch.setattr(collector, "state", SimpleNamespace(contests_db_path=_unavailable))

    with pytest.raises(RuntimeError, match="Contest DB unavailable for primary live selection"):
        _collect(monkeypatch, tmp_path, make_dk, contest_db=None, contest_id=None)


def test_primary_live_selection_raises_without_a_candidate(monkeypatch, tmp_path, make_contest_db, make_dk) -> None:
    with pytest.raises(RuntimeError, match="No contest found for sport=NBA"):
        _collect(monkeypatch, tmp_path, make_dk, contest_db=make_contest_db(by_id=_ROW), contest_id=None)


def test_explicit_id_without_a_db_reads_contest_detail_and_its_fallback_keys(monkeypatch, tmp_path, make_dk) -> None:
    detail = {
        "contestDetail": {
            "name": "FromDetail",
            "draftGroupId": 9,
            "contestStartTime": "2026-01-02T20:00:00Z",
            "entryFee": 10,
            "maximumEntries": 50,
            "payoutSummary": [],
            "totalPrizePool": "",
            "totalPayouts": 1000,
            "maxEntryCount": 3,
            "contestStatus": "Live",
        }
    }
    dk = make_dk(detail=detail, standings_rows=[["header"], ["row"]], leaderboard={})

    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=None, dk=dk, contest_id=999)

    fields = ("contest_id", "name", "draft_group", "start_time_utc", "positions_paid", "prize_pool")
    assert {key: raw["contest"][key] for key in fields} == {
        "contest_id": 999,
        "name": "FromDetail",
        "draft_group": 9,
        "start_time_utc": "2026-01-02T20:00:00Z",
        "positions_paid": None,  # empty payout summary
        "prize_pool": 1000,  # first non-blank prize key
    }
    limits = ("max_entries", "max_entries_per_user", "state")
    assert {key: raw["contest"][key] for key in limits} == {
        "max_entries": 50,
        "max_entries_per_user": 3,
        "state": "live",
    }
    assert raw["candidates"] == []


def test_contest_detail_with_no_prize_or_per_user_keys_leaves_them_none(monkeypatch, tmp_path, make_dk) -> None:
    dk = make_dk(
        detail={"contestDetail": {"name": "Bare", "draftGroupId": 9}},
        standings_rows=[["header"], ["row"]],
        leaderboard={},
    )

    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=None, dk=dk, contest_id=999)

    assert raw["contest"]["name"] == "Bare"
    assert raw["contest"]["prize_pool"] is None
    assert raw["contest"]["max_entries_per_user"] is None
    assert raw["contest"]["state"] is None


def test_leaderboard_payouts_skip_rows_without_a_dict_entry_key_or_cash(make_dk) -> None:
    leaderboard = {
        "leaderBoard": [
            "not-a-row",
            {"winningValue": "5.00"},
            {"entryKey": "", "winningValue": "5.00"},
            {"entryKey": "no-cash"},
            {"entryId": "e2", "winningValue": "2.50"},
            {"entry_id": 7, "winningValue": "1.00"},
        ]
    }

    assert collector._fetch_leaderboard_payouts(make_dk(leaderboard=leaderboard), 5) == {"e2": 250, "7": 100}


@pytest.mark.parametrize("payload", [{"leaderBoard": "not-a-list"}, {}, ["not", "a", "dict"]])
def test_leaderboard_payouts_are_empty_for_a_malformed_payload(make_dk, payload) -> None:
    dk = make_dk()
    dk._leaderboard = payload

    assert collector._fetch_leaderboard_payouts(dk, 5) == {}


def test_collector_opens_and_closes_its_own_db_from_the_state_path(
    monkeypatch, tmp_path, make_contest_db, make_dk
) -> None:
    opened: list[str] = []
    db = make_contest_db(by_id=_ROW)

    def _open(path):
        opened.append(path)
        return db

    monkeypatch.setattr(collector, "state", SimpleNamespace(contests_db_path=lambda: tmp_path / "contests.db"))
    monkeypatch.setattr(collector, "ContestDatabase", _open)

    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=None)

    assert opened == [str(tmp_path / "contests.db")]
    assert raw["contest"]["contest_id"] == 321
    assert db.closed is True  # a DB the collector opened itself is closed


@pytest.mark.parametrize(
    "error",
    [OSError("no state dir"), RuntimeError("DFS_STATE_DIR is not set"), sqlite3.OperationalError("unable to open")],
    ids=["os_error", "state_dir_unset", "sqlite_error"],
)
def test_collector_runs_without_a_db_when_opening_it_fails(monkeypatch, tmp_path, make_dk, error) -> None:
    def _unavailable():
        raise error

    monkeypatch.setattr(collector, "state", SimpleNamespace(contests_db_path=_unavailable))
    dk = make_dk(
        detail={"contestDetail": {"name": "FromDetail", "draftGroupId": 9}}, standings_rows=[["header"], ["row"]]
    )

    raw = _collect(monkeypatch, tmp_path, make_dk, contest_db=None, dk=dk, contest_id=999)

    assert raw["contest"]["name"] == "FromDetail"
    assert raw["candidates"] == []
