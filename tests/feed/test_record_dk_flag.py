"""``snapshot_feed.py --record-dk``: the normal feed run, production wiring and all, plus its recording."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dk_results.cli import snapshot_feed
from dk_results.feed import default_writer, record_run
from dk_results.feed.dk_recording import Recording, read_recording
from dk_results.services.snapshot_v3 import collector
from tests.clock_lock import fixed_clock
from tests.feed.replay_dk import ReplayDraftKings

SHA = "fedcba9876543210fedcba9876543210fedcba98"


class _MemoryStore:
    """The R2 bucket, in memory."""

    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}

    def get_json(self, key: str) -> dict[str, Any] | None:
        return self.objects.get(key)

    def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
        self.objects[key] = json.loads(json.dumps(body))


@pytest.fixture
def committed(recorded_run_dir: Path) -> Recording:
    return read_recording(recorded_run_dir)


@pytest.fixture
def store(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    committed: Recording,
    seed_contest_db: Callable,
    fake_sheet: Any,
    fake_sender: Any,
) -> Iterator[_MemoryStore]:
    """The R2 bucket the run uploads to, with every other edge past DraftKings faked as well.

    The CLI builds these edges itself: settings, logging, R2, sheets, Discord, the contest DB at
    ``DFS_STATE_DIR`` (seeded with the recording's rows), the salary download dir and the VIP list.
    """
    (tmp_path / "state").mkdir()
    seed_contest_db(tmp_path / "state" / "contests.db", committed.contests).close()
    memory = _MemoryStore()
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DK_RESULTS_COMMIT", SHA)
    # Notifications off: the stale-cookie alert must not send or record anything during the test.
    # Extras off: the committed recording predates them, so it holds no lineups but the VIPs'.
    monkeypatch.setattr(
        snapshot_feed,
        "load_and_apply_settings",
        lambda: SimpleNamespace(discord_notifications_enabled=False, stat_line_extras_enabled=False),
    )
    monkeypatch.setattr(snapshot_feed, "configure_logging", lambda **_: None)
    monkeypatch.setattr(snapshot_feed.R2ObjectStore, "from_env", classmethod(lambda cls: memory))
    monkeypatch.setattr(default_writer, "sheet_for_sport", lambda _sport: fake_sheet)
    monkeypatch.setattr(default_writer, "build_bonus_sender", lambda: fake_sender)
    for module in (collector,):
        monkeypatch.setattr(module, "SALARY_DIR", str(tmp_path / "salary"))
    for module in (default_writer, collector, record_run):
        monkeypatch.setattr(module, "load_vips", lambda: list(committed.vips))
    # Code that reads the clock without an injected `now` (the writer's sheet time) sees the recording's too.
    with fixed_clock(committed.clock):
        yield memory


def test_record_dk_records_the_production_feed_run_it_uploads(
    tmp_path: Path, committed: Recording, store: _MemoryStore, stamped_timestamps_normalized: Callable
) -> None:
    out = tmp_path / "recording"
    argv = ["-s", *committed.sports, "--standings-limit", str(committed.standings_limit), "--record-dk", str(out)]

    # The recording's clock, not the wall clock: the completed-contest fill is chosen by an 18-hour
    # window ending at the clock, and would drop the recording's NBA fill once that window closes.
    status = snapshot_feed.main(argv, dk=ReplayDraftKings(committed.calls))

    recorded = read_recording(out)
    (uploaded,) = (body for key, body in store.objects.items() if key.startswith("snapshots/"))
    assert status == 0
    assert uploaded == json.loads(json.dumps(recorded.payload))
    assert stamped_timestamps_normalized(recorded.payload) == {
        **stamped_timestamps_normalized(committed.payload),
        "producer_commit": SHA,
    }
    # The same calls, by match key. How often each repeats is the feed's business: #398 fetches each sport once.
    assert {call.key for call in recorded.calls} == {call.key for call in committed.calls}
    assert (recorded.sports, recorded.vips, recorded.contests) == (committed.sports, committed.vips, committed.contests)
    # The clock recorded is the one the run used.
    assert (recorded.producer_commit, recorded.clock) == (SHA, committed.clock)


def test_record_dk_records_the_completed_fill_calls_even_when_the_cache_is_warm(
    tmp_path: Path, committed: Recording, store: _MemoryStore
) -> None:
    # A normal feed run warms the real cache (under DFS_STATE_DIR) with the NBA completed-contest fill.
    with fixed_clock(committed.clock):
        record_run.build_live_snapshot(
            committed.sports,
            standings_limit=committed.standings_limit,
            dk=ReplayDraftKings(committed.calls),
            now=committed.clock,
        )
    assert [path.name for path in (tmp_path / "state" / "completed_contests").iterdir()] == ["198714701.json"]
    out = tmp_path / "recording"
    argv = ["-s", *committed.sports, "--standings-limit", str(committed.standings_limit), "--record-dk", str(out)]

    status = snapshot_feed.main(argv, dk=ReplayDraftKings(committed.calls), now=committed.clock)

    assert status == 0
    assert {call.key for call in read_recording(out).calls} == {call.key for call in committed.calls}
