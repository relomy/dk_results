"""The time a run can lose, what runs share, and what happens to the files they keep."""

from __future__ import annotations

import datetime
import itertools
import json
import logging
import os
import threading
from typing import Any

import pytest
import requests

from dk_results.stat_lines import StatLines

NOW = datetime.datetime(2026, 10, 4, 18, 0, tzinfo=datetime.UTC)
# ``DraftKings``' own timeout, used when none is given.
CLIENT_TIMEOUT_SEC = 15


def _logged(caplog) -> list[tuple[str, str]]:
    return [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "dk_results.stat_lines.refresh"]


def test_a_hanging_pair_costs_one_pair_wait_and_one_single_wait(make_contest, run):
    class Hanging(make_contest):
        """Pairs hang until their timeout; each single takes all of its own, and the four must overlap."""

        def __init__(self) -> None:
            super().__init__()
            self.elapsed = 0.0
            self._waiting = threading.Barrier(4, action=self._singles_waited, timeout=5)

        def _singles_waited(self) -> None:
            self.elapsed += CLIENT_TIMEOUT_SEC

        def get_entries(self, draft_group, entry_keys, *, timeout=None, **kwargs: Any):
            self.elapsed += timeout or CLIENT_TIMEOUT_SEC
            raise requests.Timeout("timed out")

        def get_entry(self, draft_group, entry_key, *, timeout=None, **kwargs: Any):
            assert timeout is None
            self._waiting.wait()
            return super().get_entry(draft_group, entry_key)

    contest = Hanging()

    fetched = run(contest, 0)

    assert len(fetched.vip_lineups) == 4
    assert contest.elapsed == 5 + CLIENT_TIMEOUT_SEC


def test_contests_in_a_run_share_the_extra_time_budget(contest, run, state_dir):
    ticks = itertools.count(step=3)
    lines = StatLines(state_dir, monotonic=lambda: next(ticks))
    run(contest, 0, lines=lines)
    contest.asked.clear()

    run(contest, 0, lines=lines, contest_id=456)

    assert contest.extra_requests() == []
    assert json.loads((state_dir / "456.json").read_text(encoding="utf-8"))["extras_tried_at"] is None
    run(contest, 5, contest_id=456)
    assert len(contest.extra_requests()) == 7


def test_files_untouched_for_a_week_are_deleted(contest, run, state_dir):
    state_dir.mkdir()
    for name, days in (("1.json", 8), ("2.json", 6)):
        (state_dir / name).write_text("{}", encoding="utf-8")
        stamp = (NOW - datetime.timedelta(days=days)).timestamp()
        os.utime(state_dir / name, (stamp, stamp))

    run(contest, 0)

    assert sorted(path.name for path in state_dir.iterdir()) == ["123.json", "2.json"]


def test_a_deeply_nested_state_file_starts_fresh(contest, run, state_dir, caplog):
    state_dir.mkdir()
    (state_dir / "123.json").write_text("[" * 100_000, encoding="utf-8")

    assert len(run(contest, 0).extra_stats) == 13
    assert ("WARNING", f"stat_lines state unreadable, starting fresh: {state_dir / '123.json'}") in [
        (r.levelname, r.getMessage()) for r in caplog.records
    ]


def test_state_that_stops_saving_asks_for_no_extras(contest, run, state_dir, caplog):
    fetched = run(contest, 0, stat_lines=False)
    one_run = StatLines(state_dir).contest(contest, 123, 7, NOW)
    (state_dir / "123.json").unlink()
    (state_dir / "123.json" / "in_the_way").mkdir(parents=True)
    contest.asked.clear()

    with caplog.at_level(logging.INFO, logger="dk_results.stat_lines.refresh"):
        assert one_run.extra_stats(fetched.standings, fetched.vip_lineups) == {}

    assert contest.asked == []
    assert _logged(caplog)[0] == ("WARNING", "stat_lines state not saved contest_id=123")
    assert "extras=state_unsaved" in _logged(caplog)[1][1]


def test_without_a_state_dir_there_are_no_stat_lines(monkeypatch, caplog):
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    assert StatLines.from_state_dir(extras_enabled=True) is None
    assert _logged(caplog) == [("WARNING", "stat_lines disabled: no usable state dir")]


@pytest.mark.parametrize("completed", [False, True])
def test_a_recording_honours_a_cooldown_and_writes_nothing_back(
    contest, run, pair_rejected, monkeypatch, tmp_path, completed
):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    contest.reject_pairs = pair_rejected
    run(contest, 0)
    saved = (tmp_path / "stat_lines" / "123.json").read_text(encoding="utf-8")
    contest.reject_pairs = None
    contest.asked.clear()
    recording = StatLines.for_recording(tmp_path / "copy", extras_enabled=True)

    run(contest, 5, lines=recording, completed=completed)

    assert [len(keys) for keys in contest.asked] == [1, 1, 1, 1]
    assert (tmp_path / "stat_lines" / "123.json").read_text(encoding="utf-8") == saved


def test_a_recording_copies_no_lines_so_it_asks_for_its_own(contest, run, monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    run(contest, 0)
    contest.asked.clear()

    run(contest, 5, lines=StatLines.for_recording(tmp_path / "copy", extras_enabled=True))

    assert len(contest.extra_requests()) == 7


def test_a_recording_without_a_state_dir_says_no_cooldown_was_copied(monkeypatch, tmp_path, caplog):
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    StatLines.for_recording(tmp_path / "copy", extras_enabled=True)

    assert _logged(caplog) == [("WARNING", "stat_lines cooldowns not copied")]
