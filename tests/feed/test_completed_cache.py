"""The completed-contest cache: a completed fill downloads its DraftKings data once, a live contest never from it."""

from __future__ import annotations

import datetime
import json
import logging
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from dk_results.feed.completed_cache import CompletedContestCache
from dk_results.feed.dk_recording import read_recording
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.persistence.contestdatabase import COMPLETION_WINDOW
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.feed.replay_dk import ReplayDraftKings

NBA_ID = 198714701
NFL_ID = 198612503


class _CountingDk(ReplayDraftKings):
    """The replay port, counting every call by method; ``fail_standings`` ids return no standings."""

    def __init__(self, calls: list[Any]) -> None:
        super().__init__(calls)
        self.counts: Counter[str] = Counter()
        self.contests: Counter[tuple[str, int]] = Counter()
        self.fail_standings: set[int] = set()

    def __getattribute__(self, name: str) -> Any:
        attr = super().__getattribute__(name)
        if name.startswith("_") or not callable(attr) or name in {"counts", "contests"}:
            return attr
        counts = super().__getattribute__("counts")

        def counted(*args: Any, **kwargs: Any) -> Any:
            counts[name] += 1
            if name == "download_contest_rows" and args[0] in super(_CountingDk, self).__getattribute__(
                "fail_standings"
            ):
                return None
            return attr(*args, **kwargs)

        return counted


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture
def feed(
    state_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    seed_contest_db: Callable,
    fake_sheet: Any,
    fake_sender: Any,
    recorded_run_dir: Path,
    stamped_timestamps_normalized: Callable[[dict[str, Any]], Any],
) -> Callable[..., Any]:
    """``feed(sports, now=None, dk=None)``: one feed run over the recording: (normalized payload, dk)."""
    recording = read_recording(recorded_run_dir)
    monkeypatch.setenv("DFS_STATE_DIR", str(state_dir))
    db = seed_contest_db(tmp_path / "contests.db", recording.contests)

    def run(sports: list[str], *, now: datetime.datetime | None = None, dk: _CountingDk | None = None) -> Any:
        clock = now or recording.clock
        dk = dk or _CountingDk(recording.calls)

        @contextmanager
        def open_sources() -> Generator[SnapshotSources]:
            yield SnapshotSources(
                dk=dk, contest_db=db, now=lambda: clock, salary_dir=tmp_path / "salary", vips=tuple(recording.vips)
            )

        writer = SportProcessor(
            contest_db=db,
            sheet_factory=lambda _sport: fake_sheet,
            bonus_sender=fake_sender,
            config=SportProcessorConfig(),
            now=clock,
            vips=list(recording.vips),
        )
        (tmp_path / "salary").mkdir(exist_ok=True)
        payload = build_live_snapshot(
            sports,
            standings_limit=recording.standings_limit,
            processor=writer,
            contest_db=db,
            now=clock,
            open_sources=open_sources,
        )
        return (stamped_timestamps_normalized(payload) if payload else None), dk

    return run


def test_second_run_makes_no_draftkings_calls_for_a_completed_fill(
    feed: Any, state_dir: Path, recorded_run_dir: Path
) -> None:
    first, dk1 = feed(["NBA"])
    second, dk2 = feed(["NBA"])

    assert first is not None
    assert dk1.counts["download_contest_rows"] == 1
    assert dk1.counts["download_salary_csv"] == 1
    assert dk1.counts["get_leaderboard"] == 1
    assert dk1.counts["get_draftables"] == 1
    assert dk1.counts["get_entry"] >= 1
    assert sum(dk2.counts.values()) == 0
    assert second == first
    assert (state_dir / "completed_contests" / f"{NBA_ID}.json").is_file()


def test_a_live_contest_is_never_served_from_the_cache(feed: Any, state_dir: Path, recorded_run_dir: Path) -> None:
    feed(["NFL"])
    _, dk = feed(["NFL"])

    assert dk.counts["download_contest_rows"] == 1
    assert not (state_dir / "completed_contests").exists()


def test_a_failed_fetch_is_not_saved_and_is_retried(feed: Any, state_dir: Path, recorded_run_dir: Path) -> None:
    dk = _CountingDk(read_recording(recorded_run_dir).calls)
    dk.fail_standings = {NBA_ID}
    payload, dk = feed(["NBA"], dk=dk)

    assert payload is None
    assert not (state_dir / "completed_contests" / f"{NBA_ID}.json").exists()

    payload, dk = feed(["NBA"])
    assert payload is not None
    assert dk.counts["download_contest_rows"] == 1


def test_an_entry_past_the_window_is_deleted(feed: Any, state_dir: Path, recorded_run_dir: Path) -> None:
    feed(["NBA"])
    entry = state_dir / "completed_contests" / f"{NBA_ID}.json"
    stale = state_dir / "completed_contests" / "1.json"
    stale.write_text(json.dumps({"dk_id": 1, "completed_at": "2026-12-01T00:00:00Z", "calls": {}}))

    CompletedContestCache(entry.parent).purge(read_recording(recorded_run_dir).clock)

    assert entry.exists()
    assert not stale.exists()
    CompletedContestCache(entry.parent).purge(
        read_recording(recorded_run_dir).clock + COMPLETION_WINDOW + datetime.timedelta(days=1)
    )
    assert not entry.exists()


def test_an_unreadable_entry_falls_back_to_a_fresh_fetch(
    feed: Any, state_dir: Path, recorded_run_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first, _ = feed(["NBA"])
    entry = state_dir / "completed_contests" / f"{NBA_ID}.json"
    entry.write_text("{not json")

    with caplog.at_level(logging.WARNING, logger="dk_results.feed.completed_cache"):
        second, dk = feed(["NBA"])

    assert second == first
    assert dk.counts["download_contest_rows"] == 1
    assert any("unreadable" in r.getMessage() for r in caplog.records)
    assert json.loads(entry.read_text())["dk_id"] == NBA_ID
