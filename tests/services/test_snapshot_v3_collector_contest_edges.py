"""Contest edges through the collector seam: candidates, state, DK detail fallback, payouts, the contest DB."""

import datetime
import sqlite3
from dataclasses import replace

import pytest

from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3 import collector
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from dk_results.services.snapshot_v3.ports import SnapshotSources

_ROW = ContestRow(
    dk_id=321, name="C", draft_group=8, positions_paid=10, start_date="2026-01-04", entry_fee=5, entries=100
)


def _collect(make_sources, make_dk, *, contest_db, dk=None, contest_id=321):
    dk = dk or make_dk(standings_rows=[["header"], ["row"]], leaderboard={})
    return collector.collect_snapshot(sport="NBA", contest_id=contest_id, sources=make_sources(dk, contest_db)).bundle


def test_primary_live_selection_summarizes_the_top_candidates_in_selection_order(
    make_sources, make_contest_db, make_dk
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

    raw = _collect(make_sources, make_dk, contest_db=db, contest_id=None)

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
    reason = raw["selection_reason"]
    assert reason["mode"] == "primary_live"
    assert reason["criteria"]["sport"] == "NBA"
    assert reason["criteria"]["keyword"] == collector._sport_choices()["NBA"].keyword
    assert reason["selected_from_candidate_count"] == 6


def test_explicit_id_selection_reason_names_only_the_contest_id(make_sources, make_contest_db, make_dk) -> None:
    raw = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=_ROW))

    assert raw["selection_reason"]["mode"] == "explicit_id"
    assert raw["selection_reason"]["criteria"] == {"contest_id": "321"}
    assert raw["candidates"] == []


@pytest.mark.parametrize(
    ("status", "completed", "expected"),
    [
        ("In Progress", 0, "live"),
        ("started", 0, "live"),
        ("Final", 0, "completed"),
        ("anything", "true", "completed"),
        ("Canceled", 0, "cancelled"),
        ("open", 0, "upcoming"),
        ("Scheduled", 0, "upcoming"),
        ("mystery", 0, None),
        (None, 0, None),
        ("  ", None, None),
    ],
)
def test_contest_state_is_normalized_from_the_db_row(
    make_sources, make_contest_db, make_dk, status, completed, expected
) -> None:
    row = replace(_ROW, contest_state=status, contest_completed=completed)

    raw = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=row))

    assert raw["contest"]["state"] == expected


def test_sources_without_a_db_never_open_the_configured_one(monkeypatch, tmp_path, make_dk) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    sources = SnapshotSources(
        dk=make_dk(), contest_db=None, now=lambda: datetime.datetime.now(datetime.UTC), salary_dir=tmp_path, vips=()
    )

    with pytest.raises(RuntimeError, match="Contest DB unavailable for primary live selection"):
        collector.collect_snapshot(sport="NBA", sources=sources)
    assert list(tmp_path.iterdir()) == []  # no contests.db was opened (sqlite creates the file on open)


def test_primary_live_selection_raises_without_a_candidate(make_sources, make_contest_db, make_dk) -> None:
    with pytest.raises(RuntimeError, match="No contest found for sport=NBA"):
        _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=_ROW), contest_id=None)


def test_explicit_id_without_a_db_reads_contest_detail_and_its_fallback_keys(make_sources, make_dk) -> None:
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

    raw = _collect(make_sources, make_dk, contest_db=None, dk=dk, contest_id=999)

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


def test_contest_detail_with_no_prize_or_per_user_keys_leaves_them_none(make_sources, make_dk) -> None:
    dk = make_dk(
        detail={"contestDetail": {"name": "Bare", "draftGroupId": 9}},
        standings_rows=[["header"], ["row"]],
        leaderboard={},
    )

    raw = _collect(make_sources, make_dk, contest_db=None, dk=dk, contest_id=999)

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


def test_production_sources_open_the_contest_db_under_the_state_dir_and_close_it_on_exit(
    monkeypatch, tmp_path, make_dk
) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    with collector.production_sources(dk=make_dk()) as sources:
        db = sources.contest_db
        assert isinstance(db, ContestDatabase)
        assert db.sqlite_path == str(tmp_path / "contests.db")
        assert db.conn.execute("select 1").fetchone() == (1,)
        assert (sources.salary_dir, sources.now().utcoffset()) == (repo_file("salary"), datetime.timedelta(0))

    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        db.conn.execute("select 1")


@pytest.mark.parametrize("unopenable", ["parent_dir_missing", "db_path_is_a_dir"])
def test_production_sources_have_no_db_when_it_fails_to_open(monkeypatch, tmp_path, make_dk, unopenable) -> None:
    if unopenable == "parent_dir_missing":
        (tmp_path / "not_a_dir").touch()  # the state dir's parent is a file, so the dir can't be made (OSError)
        state_dir = tmp_path / "not_a_dir" / "state"
    else:
        (tmp_path / "contests.db").mkdir()  # sqlite can't open a directory (sqlite3.Error)
        state_dir = tmp_path
    monkeypatch.setenv("DFS_STATE_DIR", str(state_dir))

    with collector.production_sources(dk=make_dk()) as sources:
        assert sources.contest_db is None


def test_production_sources_have_no_db_when_no_state_dir_is_configured(monkeypatch, make_dk) -> None:
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)  # contests_db_path raises RuntimeError

    with collector.production_sources(dk=make_dk()) as sources:
        assert sources.contest_db is None


def test_production_sources_have_no_live_golf_unless_given_a_source(monkeypatch, make_dk) -> None:
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)
    live_golf = LiveGolfSource(lambda: pytest.fail("nothing here reads the live field"))

    with (
        collector.production_sources(dk=make_dk()) as bare,
        collector.production_sources(dk=make_dk(), live_golf=live_golf) as given,
    ):
        assert (bare.live_golf, given.live_golf) == (None, live_golf)


def test_production_sources_keep_a_falsy_dk_client(monkeypatch, make_dk) -> None:
    class _EmptyDK(make_dk):
        def __len__(self) -> int:
            return 0

    dk = _EmptyDK()
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    with collector.production_sources(dk=dk) as sources:
        assert sources.dk is dk
