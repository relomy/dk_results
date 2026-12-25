"""``results/recent.json``: which contests it adds, when it downloads or uploads, and what an entry is paid."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dk_results.domain.sport import get_sport_choices
from dk_results.feed.object_store import ObjectStoreError
from dk_results.feed.recent_results import (
    RECENT_KEY,
    RecentContest,
    RecentEntry,
    StandingsEntry,
    is_final,
    parse_entries,
    resolve_payouts,
    update_recent_results,
)
from dk_results.persistence.contestdatabase import ContestDatabase
from tests.feed.conftest import HEADER, NOW, FakeDk, FakeStore, add_completed, save, standings


def run(store: FakeStore, dk: FakeDk, db: ContestDatabase, contest_dir: Path, **kwargs: Any) -> bool:
    return update_recent_results(
        store, dk, db, get_sport_choices(), ["NBA"], NOW, contest_dir=str(contest_dir), **kwargs
    )


def test_an_entry_ranked_below_500_is_published(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1, positions_paid=300, total_prizes=7500)
    save(tmp_path, 1, standings(600))
    store, dk = FakeStore(), FakeDk()

    assert run(store, dk, db, tmp_path) is True

    (contest,) = store.objects[RECENT_KEY]["contests"]
    assert contest["entry_count"] == 600
    assert contest["entries"][599] == {"name": "user600", "rank": 600, "points": 400.0, "payout_cents": 0}
    assert contest["entries"][0]["payout_cents"] == 2500
    assert {key: contest[key] for key in contest if key != "entries"} == {
        "contest_id": "1",
        "sport": "NBA",
        "name": "NBA $25 Double Up",
        "start_time": "2026-12-13T00:00:00Z",
        "completed_at": "2026-12-13T05:00:00Z",
        "entry_fee_cents": 2500,
        "entry_count": 600,
        "paid_places": 300,
        "is_primary": True,
    }
    assert dk.calls == [("leaderboard", 1)]


def test_a_second_run_with_nothing_new_calls_draftkings_for_nothing_and_uploads_nothing(
    db: ContestDatabase, tmp_path: Path
) -> None:
    add_completed(db, 1)
    save(tmp_path, 1, standings(10))
    store, dk = FakeStore(), FakeDk()
    run(store, dk, db, tmp_path)
    dk.calls.clear()

    assert run(store, dk, db, tmp_path) is False

    assert dk.calls == []
    assert store.puts == [RECENT_KEY]


def test_a_final_saved_file_is_used_without_downloading_the_standings_again(
    db: ContestDatabase, tmp_path: Path
) -> None:
    add_completed(db, 1)
    save(tmp_path, 1, standings(10))
    dk = FakeDk()

    run(FakeStore(), dk, db, tmp_path)

    assert ("rows", 1) not in dk.calls


def test_a_saved_file_that_is_not_final_is_downloaded_again(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1)
    save(tmp_path, 1, standings(10, remaining="12.5"))
    dk, store = FakeDk({1: standings(10)}), FakeStore()

    run(store, dk, db, tmp_path)

    assert ("rows", 1) in dk.calls
    assert store.objects[RECENT_KEY]["contests"][0]["entry_count"] == 10


def test_a_contest_still_not_final_after_the_download_is_not_published_and_is_tried_next_run(
    db: ContestDatabase, tmp_path: Path
) -> None:
    add_completed(db, 1)
    save(tmp_path, 1, standings(10, remaining="3"))
    store, dk = FakeStore(), FakeDk({1: standings(10, remaining="3")})

    assert run(store, dk, db, tmp_path) is False
    assert store.puts == []
    dk.rows[1] = standings(10)
    assert run(store, dk, db, tmp_path) is True


def test_a_contest_with_no_saved_standings_file_is_left_alone(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1)
    dk = FakeDk({1: standings(10)})

    assert run(FakeStore(), dk, db, tmp_path) is False

    assert dk.calls == []


def test_a_failing_contest_is_logged_and_tried_again_without_blocking_the_others(
    db: ContestDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    add_completed(db, 1, completed_at="2026-12-13T06:00:00Z", start_date="2026-12-12 19:00:00")
    add_completed(db, 2, completed_at="2026-12-13T05:00:00Z", start_date="2026-12-11 19:00:00")
    save(tmp_path, 1, standings(10))
    save(tmp_path, 2, standings(10))
    store, dk = FakeStore(), FakeDk()
    dk.failing.add(1)

    run(store, dk, db, tmp_path)

    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["2"]
    assert "recent_results contest_id=1 failed; it is tried again next run" in caplog.messages
    dk.failing.clear()
    run(store, dk, db, tmp_path)
    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["1", "2"]


def _stored(contest_id: str, completed_at: str) -> dict[str, Any]:
    entry = RecentEntry("user1", 1, 10.5, 2500)
    return RecentContest(
        contest_id, "NBA", "NBA $25 Double Up", None, completed_at, 2500, 1, 1, True, (entry,)
    ).to_json()


def test_contests_older_than_30_days_are_dropped_and_the_drop_alone_uploads(
    db: ContestDatabase, tmp_path: Path
) -> None:
    old = _stored("9", "2026-11-13T11:59:59Z")
    fresh = _stored("8", "2026-11-14T12:00:01Z")
    store = FakeStore({"schema_version": 1, "contests": [old, fresh]})

    assert run(store, FakeDk(), db, tmp_path) is True

    assert store.objects[RECENT_KEY]["contests"] == [fresh]


def test_a_stored_record_that_is_not_a_contest_is_dropped_and_the_drop_alone_uploads(
    db: ContestDatabase, tmp_path: Path
) -> None:
    fresh = _stored("8", "2026-12-13T12:00:00Z")
    no_entries = {key: value for key, value in _stored("7", "2026-12-13T11:00:00Z").items() if key != "entries"}
    no_stamp = {**_stored("6", "2026-12-13T10:00:00Z"), "completed_at": None}
    store = FakeStore({"schema_version": 1, "contests": [fresh, no_entries, no_stamp, "junk"]})

    assert run(store, FakeDk(), db, tmp_path) is True

    assert store.objects[RECENT_KEY]["contests"] == [fresh]
    assert run(store, FakeDk(), db, tmp_path) is False


def test_a_contest_completed_more_than_30_days_ago_is_not_added(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1, completed_at="2026-11-01T00:00:00Z")
    save(tmp_path, 1, standings(10))

    assert run(FakeStore(), FakeDk(), db, tmp_path) is False


def test_one_run_tries_at_most_the_limit_newest_first_so_the_backfill_finishes_over_runs(
    db: ContestDatabase, tmp_path: Path
) -> None:
    for dk_id in range(1, 5):
        add_completed(db, dk_id, completed_at=f"2026-12-0{dk_id}T05:00:00Z")
        save(tmp_path, dk_id, standings(10))
    store, dk = FakeStore(), FakeDk()

    run(store, dk, db, tmp_path, limit=3)
    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["4", "3", "2"]
    run(store, dk, db, tmp_path, limit=3)
    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["4", "3", "2", "1"]


# Completed inside the retry window (48 hours before NOW), each started on a different day.
RETRIED = {13: "2026-12-14T05:00:00Z", 12: "2026-12-13T05:00:00Z", 11: "2026-12-12T13:00:00Z"}


def _add_saved(db: ContestDatabase, tmp_path: Path, dk_id: int, completed_at: str, *, remaining: str = "0") -> None:
    add_completed(db, dk_id, completed_at=completed_at)
    save(tmp_path, dk_id, standings(10, remaining=remaining))


def test_contests_that_are_not_final_do_not_use_up_the_adds_so_older_ones_are_still_published(
    db: ContestDatabase, tmp_path: Path
) -> None:
    for dk_id, completed_at in RETRIED.items():
        _add_saved(db, tmp_path, dk_id, completed_at, remaining="5")
    for dk_id in (2, 1):
        _add_saved(db, tmp_path, dk_id, f"2026-12-0{dk_id}T05:00:00Z")
    store, dk = FakeStore(), FakeDk({dk_id: standings(10, remaining="5") for dk_id in (13, 12, 11)})

    run(store, dk, db, tmp_path, limit=2, max_attempts=5)

    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["2", "1"]


def test_a_failing_contest_does_not_use_up_the_adds_so_older_ones_are_still_published(
    db: ContestDatabase, tmp_path: Path
) -> None:
    for dk_id in (13, 12):
        _add_saved(db, tmp_path, dk_id, RETRIED[dk_id])
    _add_saved(db, tmp_path, 1, "2026-12-01T05:00:00Z")
    store, dk = FakeStore(), FakeDk()
    dk.failing.update({13, 12})

    run(store, dk, db, tmp_path, limit=1, max_attempts=3)

    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["1"]


def test_a_run_makes_at_most_max_attempts_tries_however_many_contests_are_stuck(
    db: ContestDatabase, tmp_path: Path
) -> None:
    for dk_id, completed_at in RETRIED.items():
        _add_saved(db, tmp_path, dk_id, completed_at, remaining="5")
    _add_saved(db, tmp_path, 1, "2026-12-01T05:00:00Z")
    store, dk = FakeStore(), FakeDk({dk_id: standings(10, remaining="5") for dk_id in (13, 12, 11)})

    assert run(store, dk, db, tmp_path, limit=5, max_attempts=3) is False

    assert dk.calls == [("rows", 13), ("rows", 12), ("rows", 11)]


def _set(db: ContestDatabase, dk_id: int, **columns: Any) -> None:
    for column, value in columns.items():
        db.conn.execute(f"UPDATE contests SET {column}=? WHERE dk_id=?", (value, dk_id))
    db.conn.commit()


def _published(store: FakeStore) -> list[str]:
    return [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]]


def test_past_the_retry_window_a_contest_that_is_not_final_costs_no_call_and_no_attempt(
    db: ContestDatabase, tmp_path: Path
) -> None:
    _add_saved(db, tmp_path, 2, "2026-12-12T12:00:00Z", remaining="5")
    _add_saved(db, tmp_path, 1, "2026-12-01T05:00:00Z")
    store, dk = FakeStore(), FakeDk({2: standings(10)})

    run(store, dk, db, tmp_path, max_attempts=1)

    assert _published(store) == ["1"]
    assert dk.calls == [("leaderboard", 1)]


def test_just_inside_the_retry_window_a_contest_that_is_not_final_is_downloaded_again(
    db: ContestDatabase, tmp_path: Path
) -> None:
    _add_saved(db, tmp_path, 2, "2026-12-12T12:00:01Z", remaining="5")
    store, dk = FakeStore(), FakeDk({2: standings(10)})

    run(store, dk, db, tmp_path)

    assert _published(store) == ["2"]


def test_past_the_retry_window_a_failing_leaderboard_no_longer_holds_the_contest_back(
    db: ContestDatabase, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _add_saved(db, tmp_path, 1, "2026-12-12T12:00:00Z")
    store, dk = FakeStore(), FakeDk()
    dk.failing.add(1)

    run(store, dk, db, tmp_path)

    (contest,) = store.objects[RECENT_KEY]["contests"]
    assert [entry["payout_cents"] for entry in contest["entries"]] == [5000] * 5 + [0] * 5
    assert "recent_results contest_id=1 published without leaderboard payouts" in caplog.messages
    dk.calls.clear()
    assert run(store, dk, db, tmp_path) is False
    assert dk.calls == []


def test_a_sport_publishes_one_primary_contest_a_day_whatever_its_draft_groups(
    db: ContestDatabase, tmp_path: Path
) -> None:
    add_completed(db, 1, draft_group=7)
    add_completed(db, 2, draft_group=7, total_prizes=100)
    add_completed(db, 3, draft_group=8)
    add_completed(db, 4, draft_group=9, sport="MLB", name="MLB $25 Double Up")
    _set(db, 2, entry_fee=5)
    _set(db, 3, entry_fee=1)
    for dk_id in (1, 2, 3, 4):
        save(tmp_path, dk_id, standings(10))
    store = FakeStore()

    update_recent_results(store, FakeDk(), db, get_sport_choices(), ["NBA", "MLB"], NOW, contest_dir=str(tmp_path))

    assert sorted(_published(store)) == ["1", "4"]


def test_each_day_has_its_own_primary_contest(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1, completed_at="2026-12-12T05:00:00Z")
    add_completed(db, 2, completed_at="2026-12-13T05:00:00Z")
    for dk_id in (1, 2):
        save(tmp_path, dk_id, standings(10))
    store = FakeStore()

    run(store, FakeDk(), db, tmp_path)

    assert _published(store) == ["2", "1"]


def test_a_lower_fee_contest_is_not_primary_while_the_days_top_fee_contest_is_unfinished(
    db: ContestDatabase, tmp_path: Path
) -> None:
    add_completed(db, 1)
    add_completed(db, 2)
    _set(db, 2, entry_fee=100, status="LIVE", completed=0, completed_at=None)
    save(tmp_path, 1, standings(10))
    store, dk = FakeStore(), FakeDk()

    assert run(store, dk, db, tmp_path) is False

    assert dk.calls == []
    assert RECENT_KEY not in store.objects


def test_a_failed_upload_raises_to_the_caller(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1)
    save(tmp_path, 1, standings(10))

    class Broken(FakeStore):
        def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
            raise ObjectStoreError("down")

    with pytest.raises(ObjectStoreError):
        run(Broken(), FakeDk(), db, tmp_path)


def _entries(ranks: list[int]) -> list[StandingsEntry]:
    return [StandingsEntry(f"e{i}", f"u{i}", rank, 1.0, 0.0) for i, rank in enumerate(ranks, start=1)]


def test_the_leaderboards_payout_wins() -> None:
    payouts = resolve_payouts(
        _entries([1, 2, 3]), {"e1": 1234, "e3": 0}, paid_places=2, prize_pool_cents=1000, double_up=True
    )

    assert payouts[0] == 1234
    assert payouts[2] == 0


def test_an_entry_below_the_last_paid_place_with_no_leaderboard_payout_is_paid_0() -> None:
    payouts = resolve_payouts(_entries([1, 2, 3]), {}, paid_places=2, prize_pool_cents=None, double_up=False)

    assert payouts == [None, None, 0]


def test_a_paid_place_in_a_double_up_gets_the_equal_share() -> None:
    payouts = resolve_payouts(_entries([1, 2, 3, 4]), {}, paid_places=2, prize_pool_cents=5000, double_up=True)

    assert payouts == [2500, 2500, 0, 0]


def test_a_paid_place_outside_a_double_up_with_no_leaderboard_payout_is_null() -> None:
    payouts = resolve_payouts(_entries([1, 2, 3]), {}, paid_places=2, prize_pool_cents=5000, double_up=False)

    assert payouts == [None, None, 0]


def test_a_tie_across_the_last_paid_place_makes_every_paid_place_null_not_a_share() -> None:
    payouts = resolve_payouts(_entries([1, 2, 2, 2, 5]), {}, paid_places=3, prize_pool_cents=6000, double_up=True)

    assert payouts == [None, None, None, None, 0]


def test_a_tie_wholly_inside_the_paid_places_still_gets_the_share() -> None:
    payouts = resolve_payouts(_entries([1, 1, 3, 4]), {}, paid_places=3, prize_pool_cents=6000, double_up=True)

    assert payouts == [2000, 2000, 2000, 0]


def test_without_paid_places_nothing_is_guessed() -> None:
    payouts = resolve_payouts(_entries([1, 2]), {"e1": 500}, paid_places=None, prize_pool_cents=5000, double_up=True)

    assert payouts == [500, None]


def test_standings_are_final_only_when_no_entry_has_time_remaining() -> None:
    assert is_final(_entries([1, 2]))
    assert not is_final([*_entries([1]), StandingsEntry("x", "x", 2, 1.0, 4.5)])
    assert not is_final([])


def test_time_remaining_is_parsed_once_blank_is_zero_and_text_is_unreadable() -> None:
    rows = [HEADER, *standings(3)[1:4]]
    rows[1][3], rows[2][3], rows[3][3] = "12.5", "", "soon"

    entries = parse_entries(rows)

    assert [entry.time_remaining for entry in entries] == [12.5, 0.0, None]
    assert not is_final(entries)
    assert is_final(parse_entries([HEADER, *standings(3)[1:4]]))
    assert is_final(parse_entries([HEADER, rows[2]]))
