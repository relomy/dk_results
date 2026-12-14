"""One feed run over the recorded NFL (live) and NBA (completed): each sport is fetched once; the sheet blocks none."""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from dk_results.feed.dk_recording import Recording, read_recording
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.feed.replay_dk import ReplayDraftKings


class _CountingDraftKings(ReplayDraftKings):
    """The replay port, counting each standings and salary download."""

    def __init__(self, recording: Recording) -> None:
        super().__init__(recording.calls)
        self.standings_downloads: Counter[int] = Counter()
        self.salary_downloads: Counter[tuple[str, int]] = Counter()

    def download_contest_rows(self, contest_id: int, **kwargs: Any) -> list[list[str]] | None:
        self.standings_downloads[contest_id] += 1
        return super().download_contest_rows(contest_id, **kwargs)

    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        self.salary_downloads[(sport, draft_group)] += 1
        super().download_salary_csv(sport, draft_group, filename)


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
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., Any]:
    """``run_feed(sheet_factory)``: ``build_live_snapshot`` over the recording, as (payload, dk, db)."""
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    def run(sheet_factory: Callable[[str], Any]) -> tuple[dict[str, Any] | None, _CountingDraftKings, Any]:
        recording = read_recording(recorded_run_dir)
        db = seed_contest_db(tmp_path / "contests.db", recording.contests)
        dk = _CountingDraftKings(recording)

        @contextmanager
        def open_sources() -> Generator[SnapshotSources]:
            yield SnapshotSources(
                dk=dk, contest_db=db, now=lambda: recording.clock, salary_dir=tmp_path, vips=tuple(recording.vips)
            )

        writer = SportProcessor(
            contest_db=db,
            sheet_factory=sheet_factory,
            bonus_sender=fake_sender,
            config=SportProcessorConfig(),
            now=recording.clock,
            vips=list(recording.vips),
        )
        payload = build_live_snapshot(
            recording.sports,
            standings_limit=recording.standings_limit,
            processor=writer,
            contest_db=db,
            now=recording.clock,
            open_sources=open_sources,
        )
        return payload, dk, db

    return run


def test_each_sport_is_downloaded_once_in_one_feed_run(run_feed: Callable[..., Any], fake_sheet: Any) -> None:
    payload, dk, _db = run_feed(lambda _sport: fake_sheet)

    assert payload is not None
    assert sorted(payload["sports"]) == ["nba", "nfl"]
    assert len(dk.standings_downloads) == 2
    assert set(dk.standings_downloads.values()) == {1}
    assert len(dk.salary_downloads) == 2
    assert set(dk.salary_downloads.values()) == {1}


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
