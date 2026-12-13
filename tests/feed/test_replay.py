"""Replay a recorded feed run and require the very payload the run produced.

``tests/feed/recorded_run/`` holds the recording: today a synthetic one built from the NFL mid-slate
golden scenario, to be replaced by a real Pi run (``docs/TESTING.md``, "Recording a feed run").
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from dk_results.cli.db_main import build_live_snapshot
from dk_results.feed.dk_recording import Recording, read_recording
from dk_results.services.json_stable import to_stable_json
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.feed.replay_dk import FakeSender, FakeSheet, ReplayDraftKings, UnrecordedCall, seeded_contest_db
from tests.feed.synthetic_recording import RECORDING_DIR

STAMP = "<generated_at>"


def stamped_timestamps_normalized(payload: dict[str, Any]) -> Any:
    """``payload`` as plain JSON, with every timestamp the feed stamped itself replaced by ``STAMP``.

    The feed stamps ``generated_at`` from the wall clock, then copies it to ``snapshot_at`` and to each
    ``updated_at`` it writes; those are the only values touched, wherever they equal ``generated_at``.
    Every other field must match exactly.
    """
    plain = json.loads(to_stable_json(payload))
    stamped = plain["generated_at"]

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return STAMP if value == stamped else value

    return walk(plain)


def replay(recording: Recording, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, ReplayDraftKings]:
    """Run ``build_live_snapshot`` over the recording with every outside edge faked."""
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    db = seeded_contest_db(tmp_path / "contests.db", recording.contests)
    dk = ReplayDraftKings(recording.calls)
    clock = recording.clock
    config = SportProcessorConfig(
        salary_dir=str(tmp_path / "processor"), contest_dir=str(tmp_path), cookies_file=str(tmp_path / "cookies")
    )
    processor = SportProcessor(
        contest_db=db,
        dk=dk,
        sheet_factory=lambda _sport: FakeSheet(),
        bonus_sender=FakeSender(),
        config=config,
        now=clock.astimezone(ZoneInfo("America/New_York")),
        vips=list(recording.vips),
    )

    @contextmanager
    def open_sources() -> Generator[SnapshotSources]:
        yield SnapshotSources(
            dk=dk,
            contest_db=db,
            now=lambda: clock,
            salary_dir=tmp_path / "collector",
            vips=tuple(recording.vips),
        )

    payload = build_live_snapshot(
        recording.sports,
        standings_limit=recording.standings_limit,
        producer_commit=recording.producer_commit,
        processor=processor,
        contest_db=db,
        now=clock,
        open_sources=open_sources,
    )
    return payload, dk


def test_replaying_the_recorded_run_yields_the_recorded_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recording = read_recording(RECORDING_DIR)

    payload, _dk = replay(recording, tmp_path, monkeypatch)

    assert payload is not None
    assert stamped_timestamps_normalized(payload) == stamped_timestamps_normalized(recording.payload)


def _bump_first_number(value: Any) -> bool:
    """Add one to the first number found in ``value`` (depth first); whether one was found."""
    items = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    for key, child in items:
        if isinstance(child, int | float) and not isinstance(child, bool):
            value[key] = child + 1
            return True
        if _bump_first_number(child):
            return True
    return False


def test_a_changed_snapshot_field_fails_the_comparison(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    changed = tmp_path / "changed"
    shutil.copytree(RECORDING_DIR, changed)
    payload_file = changed / "payload.json"
    payload = json.loads(payload_file.read_text(encoding="utf-8"))
    assert _bump_first_number(payload["sports"])
    payload_file.write_text(json.dumps(payload), encoding="utf-8")
    recording = read_recording(changed)

    replayed, _dk = replay(read_recording(RECORDING_DIR), tmp_path, monkeypatch)

    assert stamped_timestamps_normalized(replayed) != stamped_timestamps_normalized(recording.payload)


def test_the_replay_port_fails_loudly_on_a_call_the_recording_lacks() -> None:
    dk = ReplayDraftKings([])

    with pytest.raises(UnrecordedCall):
        dk.get_leaderboard(1)
