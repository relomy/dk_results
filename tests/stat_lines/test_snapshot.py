"""The extras' stat lines reach the built snapshot, live and completed."""

from __future__ import annotations

import datetime
from collections.abc import Generator
from contextlib import contextmanager

import pytest
from persistence.builders import complete_contest, insert_contest

from dk_results.feed.completed_cache import CompletedContestCache
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.stat_lines import StatLines
from tests.clock_lock import fixed_clock

NOW = datetime.datetime(2026, 10, 4, 18, 0, tzinfo=datetime.UTC)
VIPS = ("Vip1", "Vip2", "Vip3", "Vip4")


class _Writer:
    def write(self, fetched) -> None:
        pass


@pytest.fixture
def build(tmp_path, state_dir):
    """``build(contest, completed=...)``: the snapshot of a run with one NFL contest, live or completed."""

    def run(dk, *, completed: bool):
        db = ContestDatabase(":memory:")
        db.ensure_schema()
        insert_contest(
            db,
            dk_id=123,
            sport="NFL",
            name="NFL Double Up",
            start_date="2026-10-04 13:00:00",
            draft_group=7,
            positions_paid=2,
            entry_fee=25,
        )
        if completed:
            complete_contest(db, 123, NOW - datetime.timedelta(hours=1))

        @contextmanager
        def sources() -> Generator[SnapshotSources]:
            yield SnapshotSources(dk=dk, contest_db=db, now=NOW, salary_dir=tmp_path, vips=VIPS)

        with fixed_clock(NOW):
            payload = build_live_snapshot(
                ["NFL"],
                processor=_Writer(),  # ty: ignore[invalid-argument-type]
                contest_db=db,
                now=NOW,
                open_sources=sources,
                completed_cache=CompletedContestCache(tmp_path / "completed_contests"),
                stat_lines=StatLines(state_dir),
            )
        db.close()
        assert payload is not None
        return {row["name"]: row.get("stats_text") for row in payload["sports"]["nfl"]["players"]}

    return run


def test_a_live_snapshot_carries_an_unheld_players_line(contest, build, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # the standings download lands in the working directory

    stats = build(contest, completed=False)

    assert stats["Bench Runner00"] == "stats of Bench Runner00"
    assert stats["Held Passer"] == "1 PaTD"


def test_a_completed_snapshot_carries_the_final_read(contest, build, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    first = build(contest, completed=True)
    contest.asked.clear()
    second = build(contest, completed=True)

    assert first["Bench Runner00"] == second["Bench Runner00"] == "stats of Bench Runner00"
    assert contest.asked == []
    # The cache saves whole responses, which name users: the extras' never go through it.
    assert "user-20" not in (tmp_path / "completed_contests" / "123.json").read_text(encoding="utf-8")
