"""One feed run over the recorded NFL (live) and NBA (completed): each sport is fetched once; the sheet blocks none."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from dk_results.feed.completed_cache import CompletedContestCache
from dk_results.feed.dk_recording import read_recording
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.clock_lock import fixed_clock
from tests.feed.conftest import CountingDraftKings


class _BrokenSheet:
    """A sheet whose every write fails."""

    def __getattr__(self, _name: str) -> Callable[..., None]:
        def fail(*_args: Any, **_kwargs: Any) -> None:
            raise RuntimeError("sheet down")

        return fail


@pytest.fixture
def run_feed(
    tmp_path: Path,
    seed_contest_db: Callable,
    fake_sender: Any,
    recorded_run_dir: Path,
) -> Callable[..., Any]:
    """``run_feed(sheet_factory)``: ``build_live_snapshot`` over the recording, as (payload, dk, db)."""

    def run(sheet_factory: Callable[[str], Any]) -> tuple[dict[str, Any] | None, CountingDraftKings, Any]:
        recording = read_recording(recorded_run_dir)
        db = seed_contest_db(tmp_path / "contests.db", recording.contests)
        dk = CountingDraftKings(recording.calls)

        @contextmanager
        def open_sources() -> Generator[SnapshotSources]:
            yield SnapshotSources(
                dk=dk, contest_db=db, now=recording.clock, salary_dir=tmp_path, vips=tuple(recording.vips)
            )

        writer = SportProcessor(
            contest_db=db,
            sheet_factory=sheet_factory,
            bonus_sender=fake_sender,
            config=SportProcessorConfig(),
            now=recording.clock,
            vips=list(recording.vips),
        )
        with fixed_clock(recording.clock):  # the envelope's `generated_at` reads the clock
            payload = build_live_snapshot(
                recording.sports,
                standings_limit=recording.standings_limit,
                processor=writer,
                contest_db=db,
                now=recording.clock,
                open_sources=open_sources,
                completed_cache=CompletedContestCache(tmp_path / "completed_contests"),
            )
        return payload, dk, db

    return run


def test_each_sport_is_downloaded_once_in_one_feed_run(run_feed: Callable[..., Any], fake_sheet: Any) -> None:
    payload, dk, _db = run_feed(lambda _sport: fake_sheet)

    assert payload is not None
    assert sorted(payload["sports"]) == ["nba", "nfl"]
    assert sorted(dk.downloads_of("download_contest_rows").values()) == [1, 1]
    assert sorted(dk.downloads_of("download_salary_csv").values()) == [1, 1]


def test_a_completed_fill_is_not_written_to_the_sheet(run_feed: Callable[..., Any], fake_sheet: Any) -> None:
    written: list[str] = []

    def sheet_factory(sport: str) -> Any:
        written.append(sport)
        return fake_sheet

    run_feed(sheet_factory)

    assert written == ["NFL"]


def test_a_failing_sheet_leaves_the_sport_in_the_snapshot(
    run_feed: Callable[..., Any], fake_sheet: Any, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="dk_results.sport_processor"):
        payload, _dk, db = run_feed(lambda _sport: _BrokenSheet())

    assert payload is not None
    assert sorted(payload["sports"]) == ["nba", "nfl"]
    assert [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR] == [
        "Error in optimal lineup: sport=NFL",
        "sheet_write failed sport=NFL",
    ]
    nfl_id = int(payload["sports"]["nfl"]["primary_contest"]["contest_id"])
    assert db.get_standings_cash_snapshot(nfl_id) is not None
