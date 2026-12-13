"""Replay a recorded feed run and require the very payload the run produced.

``tests/feed/recorded_run/`` holds the recording: a real, anonymized Pi run (``docs/TESTING.md``,
"Recording a feed run").
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable, Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from dk_results.cli.db_main import build_live_snapshot
from dk_results.feed.dk_recording import RecordedCall, Recording, read_contest_rows, read_recording
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.feed.replay_dk import ReplayDraftKings, UnrecordedCall


@pytest.fixture
def replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed_contest_db: Callable, fake_sheet: Any, fake_sender: Any
) -> Callable[[Recording], Any]:
    """``replay(recording)``: ``build_live_snapshot`` over the recording with every outside edge faked."""

    def run(recording: Recording) -> Any:
        monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
        db = seed_contest_db(tmp_path / "contests.db", recording.contests)
        assert read_contest_rows(db.conn, sorted({row["sport"] for row in recording.contests})) == recording.contests
        dk = ReplayDraftKings(recording.calls)
        clock = recording.clock
        config = SportProcessorConfig(
            salary_dir=str(tmp_path / "processor"), contest_dir=str(tmp_path), cookies_file=str(tmp_path / "cookies")
        )
        processor = SportProcessor(
            contest_db=db,
            dk=dk,
            sheet_factory=lambda _sport: fake_sheet,
            bonus_sender=fake_sender,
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

        return build_live_snapshot(
            recording.sports,
            standings_limit=recording.standings_limit,
            producer_commit=recording.producer_commit,
            processor=processor,
            contest_db=db,
            now=clock,
            open_sources=open_sources,
        )

    return run


def test_replaying_the_recorded_run_yields_the_recorded_payload(
    replay: Callable, recorded_run_dir: Path, stamped_timestamps_normalized: Callable, payload_differences: Callable
) -> None:
    recording = read_recording(recorded_run_dir)

    payload = replay(recording)

    assert payload is not None
    replayed, recorded = stamped_timestamps_normalized(payload), stamped_timestamps_normalized(recording.payload)
    assert replayed == recorded, payload_differences(replayed, recorded)


def test_a_changed_snapshot_field_fails_the_comparison(
    tmp_path: Path,
    replay: Callable,
    recorded_run_dir: Path,
    stamped_timestamps_normalized: Callable,
    payload_differences: Callable,
) -> None:
    changed = tmp_path / "changed"
    shutil.copytree(recorded_run_dir, changed)
    payload_file = changed / "payload.json"
    payload = json.loads(payload_file.read_text(encoding="utf-8"))
    sport = min(payload["sports"])  # whichever sports a re-recording holds
    leader = payload["sports"][sport]["contests"][0]["standings"][0]
    recorded_points, leader["points"] = leader["points"], 999.5
    payload_file.write_text(json.dumps(payload), encoding="utf-8")

    replayed = stamped_timestamps_normalized(replay(read_recording(recorded_run_dir)))
    expected = stamped_timestamps_normalized(read_recording(changed).payload)

    assert payload_differences(replayed, expected) == [
        f"$.sports.{sport}.contests[0].standings[0].points: {recorded_points!r} != 999.5"
    ]


def test_the_replay_port_fails_loudly_on_a_call_the_recording_lacks() -> None:
    dk = ReplayDraftKings([])

    with pytest.raises(UnrecordedCall, match=r'^not in the recording: \["get_leaderboard", \[1\], \{\}\]$'):
        dk.get_leaderboard(1)


def test_a_repeated_call_gets_the_last_recorded_response_even_when_made_once() -> None:
    first = RecordedCall("get_leaderboard", [7], {}, value={"leaderBoard": ["first fetch"]})
    last = RecordedCall("get_leaderboard", [7], {}, value={"leaderBoard": ["last fetch"]})
    dk = ReplayDraftKings([first, last])

    assert dk.get_leaderboard(7) == {"leaderBoard": ["last fetch"]}
    assert dk.get_leaderboard(7, timeout=5) == {"leaderBoard": ["last fetch"]}
