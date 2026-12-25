"""``results/recent.json``: which contests it adds, when it downloads or uploads, and what an entry is paid."""

from __future__ import annotations

import datetime
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from persistence.builders import insert_contest

from dk_results.domain.sport import get_sport_choices
from dk_results.feed.object_store import ObjectStoreError
from dk_results.feed.recent_results import (
    RECENT_KEY,
    StandingsEntry,
    is_final,
    resolve_payouts,
    standings_path,
    update_recent_results,
)
from dk_results.persistence.contestdatabase import ContestDatabase

NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)
HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"]


class FakeStore:
    def __init__(self, recent: dict[str, Any] | None = None) -> None:
        self.objects: dict[str, dict[str, Any]] = {} if recent is None else {RECENT_KEY: recent}
        self.puts: list[str] = []

    def get_json(self, key: str) -> dict[str, Any] | None:
        value = self.objects.get(key)
        return None if value is None else json.loads(json.dumps(value))

    def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
        self.objects[key] = json.loads(json.dumps(body))
        self.puts.append(key)


class FakeDk:
    def __init__(self, rows: dict[int, list[list[str]]] | None = None) -> None:
        self.rows = rows or {}
        self.leaderboards: dict[int, dict[str, Any]] = {}
        self.calls: list[tuple[str, int]] = []
        self.failing: set[int] = set()

    def download_contest_rows(
        self,
        contest_id: int,
        /,
        *,
        timeout: int = 30,
        cookies_dump_file: str | None = None,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None:
        self.calls.append(("rows", contest_id))
        return self.rows.get(contest_id)

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        self.calls.append(("leaderboard", contest_id))
        if contest_id in self.failing:
            raise RuntimeError("leaderboard down")
        return self.leaderboards.get(contest_id, {"leaderBoard": []})


def standings(count: int, *, remaining: str = "0", tie_at: int | None = None) -> list[list[str]]:
    """A standings CSV: ``count`` entries ranked 1..count with falling points (or all tied at rank ``tie_at``)."""
    rows = [HEADER]
    for index in range(1, count + 1):
        rank = tie_at if tie_at is not None and index >= tie_at else index
        rows.append([str(rank), f"e{index}", f"user{index}", remaining, str(1000 - index), "NBA lineup"])
    rows.append(["", "", "", "", "", "", "Player", "10%"])
    return rows


def save(contest_dir: Path, dk_id: int, rows: list[list[str]]) -> None:
    contest_dir.mkdir(exist_ok=True)
    standings_path(contest_dir, dk_id).write_text("\n".join(",".join(row) for row in rows), encoding="utf-8")


@pytest.fixture
def db() -> Iterator[ContestDatabase]:
    database = ContestDatabase(":memory:")
    database.ensure_schema()
    yield database
    database.close()


def add_completed(
    db: ContestDatabase,
    dk_id: int,
    *,
    completed_at: str = "2026-12-13T05:00:00Z",
    name: str = "NBA $25 Double Up",
    sport: str = "NBA",
    positions_paid: int | None = 5,
    total_prizes: int = 250,
    draft_group: int | None = None,
) -> None:
    insert_contest(
        db,
        dk_id=dk_id,
        sport=sport,
        name=name,
        start_date="2026-12-12 19:00:00",
        draft_group=draft_group or dk_id,
        total_prizes=total_prizes,
        entries=10,
        positions_paid=positions_paid,
        entry_fee=25,
        completed=1,
        status="COMPLETED",
    )
    db.conn.execute("UPDATE contests SET completed_at=? WHERE dk_id=?", (completed_at, dk_id))
    db.conn.commit()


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
    add_completed(db, 1, completed_at="2026-12-13T06:00:00Z")
    add_completed(db, 2, completed_at="2026-12-13T05:00:00Z")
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


def test_contests_older_than_30_days_are_dropped_and_the_drop_alone_uploads(
    db: ContestDatabase, tmp_path: Path
) -> None:
    old = {"contest_id": "9", "completed_at": "2026-11-13T11:59:59Z"}
    fresh = {"contest_id": "8", "completed_at": "2026-11-14T12:00:01Z"}
    store = FakeStore({"schema_version": 1, "contests": [old, fresh]})

    assert run(store, FakeDk(), db, tmp_path) is True

    assert store.objects[RECENT_KEY]["contests"] == [fresh]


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


def test_only_each_draft_groups_primary_contest_is_published(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1, draft_group=7)
    add_completed(db, 2, draft_group=7, total_prizes=100)
    db.conn.execute("UPDATE contests SET entry_fee=5 WHERE dk_id=2")
    db.conn.commit()
    for dk_id in (1, 2):
        save(tmp_path, dk_id, standings(10))
    store = FakeStore()

    run(store, FakeDk(), db, tmp_path)

    assert [c["contest_id"] for c in store.objects[RECENT_KEY]["contests"]] == ["1"]


def test_a_failed_upload_raises_to_the_caller(db: ContestDatabase, tmp_path: Path) -> None:
    add_completed(db, 1)
    save(tmp_path, 1, standings(10))

    class Broken(FakeStore):
        def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
            raise ObjectStoreError("down")

    with pytest.raises(ObjectStoreError):
        run(Broken(), FakeDk(), db, tmp_path)


def _entries(ranks: list[int]) -> list[StandingsEntry]:
    return [StandingsEntry(f"e{i}", f"u{i}", rank, 1.0, "0") for i, rank in enumerate(ranks, start=1)]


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
    assert not is_final([*_entries([1]), StandingsEntry("x", "x", 2, 1.0, "4.5")])
    assert not is_final([])
