"""The recorder: what it keeps, and that none of it is a secret."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any

import pytest

from dk_results.feed.dk_recording import (
    SCRUBBED,
    RecordedCall,
    Recording,
    RecordingDraftKings,
    match_key,
    read_recording,
    scrub,
    write_recording,
)
from tests.feed.synthetic_recording import RECORDING_DIR, record_scenario

FORBIDDEN_TEXT = (
    re.compile(r"discord(?:app)?\.com/api/webhooks", re.IGNORECASE),
    re.compile(r"/webhooks?/", re.IGNORECASE),
    re.compile(r"\bBearer\s+\S", re.IGNORECASE),
    re.compile(r"\b(?:set-)?cookie\b", re.IGNORECASE),
    re.compile(r"\bauthorization\b", re.IGNORECASE),
    re.compile(r"\b(?:x-)?auth[-_]token\b", re.IGNORECASE),
)
WEBHOOK = "https://discord.com/api/webhooks/123456/abcdefSECRET"


def _files(directory: Path) -> list[Path]:
    return sorted(path for path in directory.iterdir() if path.is_file())


def assert_no_secrets(directory: Path) -> None:
    for path in _files(directory):
        text = path.read_text(encoding="utf-8")
        for pattern in FORBIDDEN_TEXT:
            assert not pattern.search(text), f"{path.name} matches {pattern.pattern}"


def test_the_committed_recording_carries_no_secret() -> None:
    assert_no_secrets(RECORDING_DIR)


def test_a_freshly_recorded_run_carries_no_secret(tmp_path: Path) -> None:
    record_scenario(tmp_path)

    assert {path.name for path in _files(tmp_path)} >= {"recording.json", "contests.json", "payload.json"}
    assert_no_secrets(tmp_path)


def test_scrub_drops_secret_keys_and_replaces_secret_looking_text() -> None:
    dirty = {
        "Cookie": "sid=abc",
        "headers": {"Authorization": "Bearer tok123"},
        "note": f"posted to {WEBHOOK} ok",
        "rows": [["a", "Bearer abc.def"], ["ok"]],
        "score": 3,
    }

    clean = scrub(dirty)

    assert clean == {
        "headers": {},
        "note": f"posted to {SCRUBBED} ok",
        "rows": [["a", SCRUBBED], ["ok"]],
        "score": 3,
    }


class _LeakyDk:
    def get_entry(self, draft_group: int, entry_key: str, **_kwargs: Any) -> dict[str, Any]:
        return {"entries": [], "Set-Cookie": "sid=abc", "debug": WEBHOOK}

    def get_leaderboard(self, contest_id: int, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError(f"failed posting {WEBHOOK}")


def test_the_recorder_scrubs_what_it_keeps_and_passes_the_real_result_through(tmp_path: Path) -> None:
    recorder = RecordingDraftKings(_LeakyDk())

    real = recorder.get_entry(7, "e1", timeout=5, session=object())
    with pytest.raises(RuntimeError, match="failed posting"):
        recorder.get_leaderboard(9)
    write_recording(
        tmp_path,
        Recording(["NFL"], 5, None, datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC), [], [], recorder.calls, {}),
    )

    assert real["Set-Cookie"] == "sid=abc"
    assert_no_secrets(tmp_path)
    kept = read_recording(tmp_path).calls
    assert [(call.method, call.args, call.kwargs) for call in kept] == [
        ("get_entry", [7, "e1"], {}),
        ("get_leaderboard", [9], {}),
    ]
    assert kept[1].error == {"type": "RuntimeError", "message": f"failed posting {SCRUBBED}"}


def test_a_call_is_matched_by_its_data_not_its_timeout_session_or_local_paths() -> None:
    assert match_key("get_entry", (1, "e"), {"timeout": 5, "session": object()}) == match_key("get_entry", (1, "e"), {})
    assert match_key("download_salary_csv", ("NFL", 2, "/tmp/a.csv"), {}) == match_key(
        "download_salary_csv", ("NFL", 2, "/elsewhere/b.csv"), {}
    )
    assert match_key("download_contest_rows", (3,), {"contest_dir": "/x", "cookies_dump_file": "/y"}) == match_key(
        "download_contest_rows", (3,), {}
    )
    assert match_key("get_entry", (1, "e"), {}) != match_key("get_entry", (1, "f"), {})


def test_the_recording_round_trips_standings_rows_and_salary_bytes(tmp_path: Path) -> None:
    rows = [["a", "b,c", 'd"e'], ["", "line\nbreak", "x"]]
    calls = [
        RecordedCall("download_contest_rows", [1], {}, standings_rows=rows),
        RecordedCall("download_contest_rows", [2], {}, standings_rows=None),
        RecordedCall("download_salary_csv", ["NFL", 3], {}, salary_csv=b"A,B\r\n1,2\r\n"),
    ]
    clock = datetime.datetime(2026, 1, 1, 12, tzinfo=datetime.UTC)

    write_recording(tmp_path, Recording(["NFL"], 5, "abc", clock, ["v"], [{"dk_id": 1}], calls, {"x": 1}))
    back = read_recording(tmp_path)

    assert back.calls == calls
    assert (back.clock, back.vips, back.contests, back.payload) == (clock, ["v"], [{"dk_id": 1}], {"x": 1})
    assert json.loads((tmp_path / "recording.json").read_text())["calls"][1]["standings_file"] is None
