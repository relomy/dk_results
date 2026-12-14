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

_NOW = datetime.datetime(2026, 1, 5, 12, 0, tzinfo=datetime.UTC)

_ROW = ContestRow(
    dk_id=321, name="C", draft_group=8, positions_paid=10, start_date="2026-01-04", entry_fee=5, entries=100
)


def _collect(make_sources, make_dk, *, contest_db, dk=None, contest_id=321):
    dk = dk or make_dk(standings_rows=[["header"], ["row"]], leaderboard={})
    return collector.collect_snapshot(sport="NBA", contest_id=contest_id, sources=make_sources(dk, contest_db))


def test_primary_live_selection_takes_the_first_candidate_in_selection_order(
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

    class _RecordingDB(make_contest_db):
        requested_id = None

        def get_contest_by_id(self, contest_id):
            self.requested_id = contest_id
            return super().get_contest_by_id(contest_id)

    db = _RecordingDB(by_id=_ROW, candidates=candidates)

    bundle = _collect(make_sources, make_dk, contest_db=db, contest_id=None)

    assert db.requested_id == 4
    reason = bundle.selection_reason
    assert reason["mode"] == "primary_live"
    assert reason["criteria"]["sport"] == "NBA"
    assert reason["criteria"]["keyword"] == collector._sport_choices()["NBA"].keyword
    assert reason["selected_from_candidate_count"] == 6


def test_explicit_id_selection_reason_names_only_the_contest_id(make_sources, make_contest_db, make_dk) -> None:
    bundle = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=_ROW))

    assert bundle.selection_reason["mode"] == "explicit_id"
    assert bundle.selection_reason["criteria"] == {"contest_id": "321"}
    assert bundle.selection_reason["selected_from_candidate_count"] == 0


@pytest.mark.parametrize("positions_paid", [60, "60"])
def test_positions_paid_stored_as_text_is_a_count(make_sources, make_contest_db, make_dk, positions_paid) -> None:
    row = replace(_ROW, positions_paid=positions_paid)

    bundle = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=row))

    assert bundle.positions_paid == 60


@pytest.mark.parametrize(
    ("stored", "cents"),
    [(19.99, 1999), ("$1,000", 100000), (" 2.5 ", 250), ("", None), ("free", None), ("nan", None), (True, None)]
    + [(bad, None) for bad in ("inf", "-inf", "Infinity", "1e999", float("nan"), float("inf"), float("-inf"), 10**400)],
)
def test_contest_money_is_published_in_whole_cents(make_sources, make_contest_db, make_dk, stored, cents) -> None:
    row = replace(_ROW, entry_fee=stored, prize_pool=stored)

    bundle = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=row))

    assert (bundle.entry_fee_cents, bundle.prize_pool_cents) == (cents, cents)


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
        ("mystery", 0, "live"),
        (None, 0, "live"),
        ("  ", None, "live"),
    ],
)
def test_contest_state_is_normalized_from_the_db_row(
    make_sources, make_contest_db, make_dk, status, completed, expected
) -> None:
    row = replace(_ROW, contest_state=status, contest_completed=completed)

    bundle = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=row))

    assert bundle.state == expected


def test_unmapped_contest_state_is_logged_with_sport_and_contest_id(
    make_sources, make_contest_db, make_dk, caplog
) -> None:
    row = replace(_ROW, contest_state="LOCKED", contest_completed=0)

    with caplog.at_level("WARNING"):
        bundle = _collect(make_sources, make_dk, contest_db=make_contest_db(by_id=row))

    assert bundle.state == "live"
    assert "'LOCKED'" in caplog.text
    assert "nba contest 321" in caplog.text


def test_sources_without_a_db_never_open_the_configured_one(monkeypatch, tmp_path, make_dk) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    sources = SnapshotSources(dk=make_dk(), contest_db=None, now=_NOW, salary_dir=tmp_path, vips=())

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

    bundle = _collect(make_sources, make_dk, contest_db=None, dk=dk, contest_id=999)

    assert (bundle.contest_id, bundle.name, bundle.start_time) == ("999", "FromDetail", "2026-01-02T20:00:00Z")
    # No paid positions from an empty payout summary; the prize pool is the first non-blank prize key.
    assert (bundle.positions_paid, bundle.prize_pool_cents) == (None, 100000)
    assert (bundle.max_entries, bundle.max_entries_per_user, bundle.state) == (50, 3, "live")
    # The draftables read names the detail's draft group.
    assert (dk.draftables_requests, bundle.selection_reason["selected_from_candidate_count"]) == ([9], 0)


def test_contest_detail_with_no_prize_or_per_user_keys_leaves_them_none(make_sources, make_dk) -> None:
    dk = make_dk(
        detail={"contestDetail": {"name": "Bare", "draftGroupId": 9}},
        standings_rows=[["header"], ["row"]],
        leaderboard={},
    )

    bundle = _collect(make_sources, make_dk, contest_db=None, dk=dk, contest_id=999)

    assert bundle.name == "Bare"
    assert bundle.prize_pool_cents is None
    assert bundle.max_entries_per_user is None
    assert bundle.state == "live"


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

    with collector.production_sources(dk=make_dk(), now=_NOW) as sources:
        db = sources.contest_db
        assert isinstance(db, ContestDatabase)
        assert db.sqlite_path == str(tmp_path / "contests.db")
        assert db.conn.execute("select 1").fetchone() == (1,)
        assert (sources.salary_dir, sources.now, sources.now.utcoffset()) == (
            repo_file("salary"),
            _NOW,
            datetime.timedelta(0),
        )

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

    with collector.production_sources(dk=make_dk(), now=_NOW) as sources:
        assert sources.contest_db is None


def test_production_sources_have_no_db_when_no_state_dir_is_configured(monkeypatch, make_dk) -> None:
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)  # contests_db_path raises RuntimeError

    with collector.production_sources(dk=make_dk(), now=_NOW) as sources:
        assert sources.contest_db is None


def test_production_sources_have_no_live_golf_unless_given_a_source(monkeypatch, make_dk) -> None:
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)
    live_golf = LiveGolfSource(lambda: pytest.fail("nothing here reads the live field"))

    with (
        collector.production_sources(dk=make_dk(), now=_NOW) as bare,
        collector.production_sources(dk=make_dk(), live_golf=live_golf, now=_NOW) as given,
    ):
        assert (bare.live_golf, given.live_golf) == (None, live_golf)


def test_production_sources_keep_a_falsy_dk_client(monkeypatch, make_dk) -> None:
    class _EmptyDK(make_dk):
        def __len__(self) -> int:
            return 0

    dk = _EmptyDK()
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    with collector.production_sources(dk=dk, now=_NOW) as sources:
        assert sources.dk is dk
