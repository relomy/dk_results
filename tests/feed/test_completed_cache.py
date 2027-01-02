"""The completed-contest cache: a completed fill downloads its DraftKings data once, a live contest never from it."""

from __future__ import annotations

import datetime
import json
import logging
import shutil
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from dk_results.feed.completed_cache import ENTRY_VERSION, CachedDraftKings, CompletedContestCache
from dk_results.feed.dk_recording import read_recording
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.persistence.contestdatabase import COMPLETION_WINDOW
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.clock_lock import fixed_clock
from tests.feed.conftest import CountingDraftKings

NBA_ID = 198714701
NFL_ID = 198612503


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "state"


@pytest.fixture
def feed(
    state_dir: Path,
    tmp_path: Path,
    seed_contest_db: Callable,
    fake_sheet: Any,
    fake_sender: Any,
    recorded_run_dir: Path,
    stamped_timestamps_normalized: Callable[[dict[str, Any]], Any],
) -> Callable[..., Any]:
    """``feed(sports, now=None, dk=None)``: one feed run over the recording: (normalized payload, dk)."""
    recording = read_recording(recorded_run_dir)
    db = seed_contest_db(tmp_path / "contests.db", recording.contests)

    def run(sports: list[str], *, now: datetime.datetime | None = None, dk: CountingDraftKings | None = None) -> Any:
        clock = now or recording.clock
        dk = dk or CountingDraftKings(recording.calls)

        @contextmanager
        def open_sources() -> Generator[SnapshotSources]:
            yield SnapshotSources(
                dk=dk, contest_db=db, now=clock, salary_dir=tmp_path / "salary", vips=tuple(recording.vips)
            )

        writer = SportProcessor(
            contest_db=db,
            sheet_factory=lambda _sport: fake_sheet,
            bonus_sender=fake_sender,
            config=SportProcessorConfig(),
            now=clock,
            vips=list(recording.vips),
        )
        with fixed_clock(clock):  # the envelope's `generated_at` reads the clock
            payload = build_live_snapshot(
                sports,
                standings_limit=recording.standings_limit,
                processor=writer,
                contest_db=db,
                now=clock,
                open_sources=open_sources,
                completed_cache=CompletedContestCache(state_dir / "completed_contests"),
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
    assert dk1.counts["get_entry"] == 2
    assert dk2.counts == Counter()
    assert second == first
    assert (state_dir / "completed_contests" / f"{NBA_ID}.json").is_file()


def test_a_live_contest_is_never_served_from_the_cache(feed: Any, state_dir: Path, recorded_run_dir: Path) -> None:
    feed(["NFL"])
    _, dk = feed(["NFL"])

    assert dk.counts["download_contest_rows"] == 1
    assert not (state_dir / "completed_contests").exists()


def test_a_failed_fetch_is_not_saved_and_is_retried(feed: Any, state_dir: Path, recorded_run_dir: Path) -> None:
    dk = CountingDraftKings(read_recording(recorded_run_dir).calls)
    dk.no_standings = {NBA_ID}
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
    stale.write_text(
        json.dumps({"version": ENTRY_VERSION, "dk_id": 1, "completed_at": "2026-12-01T00:00:00Z", "calls": {}})
    )

    CompletedContestCache(entry.parent).purge(read_recording(recorded_run_dir).clock)

    assert entry.exists()
    assert not stale.exists()
    CompletedContestCache(entry.parent).purge(
        read_recording(recorded_run_dir).clock + COMPLETION_WINDOW + datetime.timedelta(days=1)
    )
    assert not entry.exists()


def test_purge_deletes_leftover_temp_files(tmp_path: Path) -> None:
    directory = tmp_path / "completed_contests"
    directory.mkdir()
    leftover = directory / "tmpabc123.tmp"
    leftover.write_text("{partial")

    CompletedContestCache(directory).purge(datetime.datetime(2026, 12, 13, tzinfo=datetime.UTC))

    assert list(directory.iterdir()) == []


def _cache_warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The warnings the cache logged (other loggers' INFO lines share the capture)."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "dk_results.feed.completed_cache" and record.levelno == logging.WARNING
    ]


def _cache_info(caplog: pytest.LogCaptureFixture) -> list[str]:
    """The INFO lines the cache logged."""
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "dk_results.feed.completed_cache" and record.levelno == logging.INFO
    ]


def test_each_run_logs_what_the_cache_served_and_what_it_fetched(
    feed: Any, state_dir: Path, recorded_run_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO):
        feed(["NBA"])
        first = _cache_info(caplog)
        caplog.clear()
        feed(["NBA"])
        second = _cache_info(caplog)

    assert first == [f"completed_cache dk_id={NBA_ID} served=0 fetched=6 saved=True"]
    assert second == [f"completed_cache dk_id={NBA_ID} served=6 fetched=0 saved=False"]


def _saved_calls(entry: Path) -> dict[str, Any]:
    return json.loads(entry.read_text())["calls"]


def _key_of(entry: Path, method: str) -> str:
    (key,) = (key for key in _saved_calls(entry) if key.startswith(f'["{method}"'))
    return key


def _corrupt(entry: Path, edit: Callable[[dict[str, Any]], None]) -> None:
    body = json.loads(entry.read_text())
    edit(body)
    entry.write_text(json.dumps(body))


def test_a_saved_call_without_its_value_is_fetched_afresh(
    feed: Any, state_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first, _ = feed(["NBA"])
    entry = state_dir / "completed_contests" / f"{NBA_ID}.json"
    key = _key_of(entry, "get_leaderboard")
    _corrupt(entry, lambda body: body["calls"][key].clear())

    with caplog.at_level(logging.WARNING):
        second, dk = feed(["NBA"])

    assert second == first
    assert dk.counts == Counter({"get_leaderboard": 1})
    assert _cache_warnings(caplog) == [f"completed_cache saved call unreadable, fetching afresh: dk_id={NBA_ID} {key}"]
    assert "value" in _saved_calls(entry)[key]


def test_a_saved_salary_that_is_not_base64_is_fetched_afresh(
    feed: Any, state_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first, _ = feed(["NBA"])
    entry = state_dir / "completed_contests" / f"{NBA_ID}.json"
    key = _key_of(entry, "download_salary_csv")
    _corrupt(entry, lambda body: body["calls"][key].update(salary_b64="not base64!"))

    with caplog.at_level(logging.WARNING):
        second, dk = feed(["NBA"])

    assert second == first
    assert dk.counts == Counter({"download_salary_csv": 1})
    assert _cache_warnings(caplog) == [f"completed_cache saved call unreadable, fetching afresh: dk_id={NBA_ID} {key}"]
    assert _saved_calls(entry)[key]["salary_b64"] != "not base64!"


def test_an_entry_of_another_version_is_fetched_afresh(
    feed: Any, state_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first, dk1 = feed(["NBA"])
    entry = state_dir / "completed_contests" / f"{NBA_ID}.json"
    _corrupt(entry, lambda body: body.update(version=ENTRY_VERSION + 1))

    with caplog.at_level(logging.WARNING):
        second, dk2 = feed(["NBA"])

    assert second == first
    assert dk2.counts == dk1.counts
    assert _cache_warnings(caplog) == [f"completed_cache entry unreadable, fetching afresh: {entry}"]
    assert json.loads(entry.read_text())["version"] == ENTRY_VERSION


def test_a_saved_salary_is_written_into_a_missing_directory(feed: Any, tmp_path: Path) -> None:
    feed(["NBA"])
    shutil.rmtree(tmp_path / "salary")

    _, dk = feed(["NBA"])

    assert dk.counts == Counter()
    assert [path.name for path in (tmp_path / "salary").iterdir()] != []


def test_an_unreadable_entry_falls_back_to_a_fresh_fetch(
    feed: Any, state_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    first, dk1 = feed(["NBA"])
    entry = state_dir / "completed_contests" / f"{NBA_ID}.json"
    entry.write_text("{not json")

    with caplog.at_level(logging.WARNING):
        second, dk2 = feed(["NBA"])

    assert second == first
    assert dk2.counts == dk1.counts
    assert _cache_warnings(caplog) == [f"completed_cache entry unreadable, fetching afresh: {entry}"]
    assert json.loads(entry.read_text())["dk_id"] == NBA_ID


def test_a_pair_is_answered_from_each_entrys_saved_response(tmp_path: Path) -> None:
    class _Dk:
        def __init__(self) -> None:
            self.asked: list[str] = []

        def get_entry(self, draft_group: int, entry_key: str, **_kwargs: Any) -> dict[str, Any]:
            self.asked.append(entry_key)
            return {"entries": [{"entryKey": entry_key}]}

    dk = _Dk()
    cached = CachedDraftKings(CompletedContestCache(tmp_path), dk, None, {})  # ty: ignore[invalid-argument-type]
    cached.get_entry(7, "e1")

    assert cached.get_entries(7, ["e1", "e2"]) == {"entries": [{"entryKey": "e1"}, {"entryKey": "e2"}]}
    assert dk.asked == ["e1", "e2"]
