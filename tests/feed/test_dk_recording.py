"""The recorder: what it keeps, that none of it is a secret, and what it reports about itself."""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from dk_results.feed.dk_recording import (
    SCRUBBED,
    RecordedCall,
    Recording,
    RecordingDraftKings,
    match_key,
    read_contest_rows,
    read_recording,
    scrub,
    write_recording,
)

FORBIDDEN_TEXT = (
    re.compile(r"discord(?:app)?\.com/api/webhooks", re.IGNORECASE),
    re.compile(r"/webhooks?/", re.IGNORECASE),
    re.compile(r"\bBearer\s+\S", re.IGNORECASE),
    re.compile(r"\b(?:set-)?cookie\b", re.IGNORECASE),
    re.compile(r"\bauthorization\b", re.IGNORECASE),
    re.compile(r"\b(?:x-)?auth[-_]token\b", re.IGNORECASE),
)
WEBHOOK = "https://discord.com/api/webhooks/123456/abcdefSECRET"
CLOCK = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
RECORDING_FILES = {"recording.json", "contests.json", "payload.json"}


def _files(directory: Path) -> list[Path]:
    return sorted(path for path in directory.iterdir() if path.is_file())


def _text_without_scrubbed_field_names(path: Path) -> str:
    """The file's text; for ``recording.json``, less ``scrubbed_fields``, which names (not holds) what was dropped."""
    text = path.read_text(encoding="utf-8")
    if path.name != "recording.json":
        return text
    meta = json.loads(text)
    meta.pop("scrubbed_fields")
    return json.dumps(meta)


def assert_no_secrets(directory: Path) -> None:
    for path in _files(directory):
        text = _text_without_scrubbed_field_names(path)
        for pattern in FORBIDDEN_TEXT:
            assert not pattern.search(text), f"{path.name} matches {pattern.pattern}"


def _meta(directory: Path) -> dict[str, Any]:
    return json.loads((directory / "recording.json").read_text(encoding="utf-8"))


def test_the_committed_recording_carries_no_secret(recorded_run_dir: Path) -> None:
    assert_no_secrets(recorded_run_dir)


def test_a_freshly_recorded_run_carries_no_secret(tmp_path: Path, record_synthetic_scenario: Callable) -> None:
    record_synthetic_scenario(tmp_path)

    # Each downloaded file is numbered by its call's position, and how many there are is the feed's business.
    kinds = {re.sub(r"_\d{4}\.csv$", "_NNNN.csv", path.name) for path in _files(tmp_path)}
    assert kinds == RECORDING_FILES | {"salary_NNNN.csv", "standings_NNNN.csv"}
    assert_no_secrets(tmp_path)


def test_the_committed_recording_identifies_no_real_draftkings_user(recorded_run_dir: Path) -> None:
    """Every username, entry key and lineup id is a ``scripts/prepare-recording.py`` stand-in: the repo is public."""
    found = _recorded_identities(recorded_run_dir)
    stand_in = {"names": r"user\d{4}(?: \(\d+/\d+\))?", "entry keys": r"9\d{9}", "lineups": r"8\d{9}"}

    real = {kind: sorted(v for v in values if not re.fullmatch(stand_in[kind], v)) for kind, values in found.items()}

    assert real == {"names": [], "entry keys": [], "lineups": []}
    firsts = ("user0001" in found["names"], "9000000001" in found["entry keys"], "8000000001" in found["lineups"])
    assert firsts == (True, True, True)


def _recorded_identities(directory: Path) -> dict[str, set[str]]:
    """Every username, entry key and lineup id in a recording dir, wherever the recorder or feed puts one."""
    meta = _meta(directory)
    sources = [meta["calls"], json.loads((directory / "payload.json").read_text(encoding="utf-8"))]
    entry_args = [call["args"][1] for call in meta["calls"] if call["method"] == "get_entry"]
    found = {
        "names": {*meta["vips"], *_field_values(sources, {"userName", "userNameOpponent", "username", "display_name"})},
        "entry keys": {*entry_args, *_field_values(sources, {"entryKey", "entry_key", "vip_entry_key", "entry_keys"})},
        "lineups": {str(value) for value in _field_values(sources, {"lineupId", "rosterKey"})},
    }
    for path in directory.glob("standings_*.csv"):
        for row in list(csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig"))))[1:]:
            found["entry keys"].update(row[1:2])  # EntryId
            found["names"].update(row[2:3])  # EntryName
    found["lineups"].discard("-1")  # DraftKings' lineupId for a hidden lineup
    for values in found.values():
        values.difference_update({"", None})
    return found


def test_every_committed_contest_had_started_when_the_run_was_recorded(recorded_run_dir: Path) -> None:
    """The DB's live query compares ``start_date`` (Eastern) with the wall clock, not the recording's.

    A row that had not started yet would go live in a later replay and ask for calls never recorded.
    """
    recording = read_recording(recorded_run_dir)
    started_by = recording.clock.astimezone(ZoneInfo("America/New_York")).strftime("%Y-%m-%d %H:%M:%S")

    assert [row["dk_id"] for row in recording.contests if row["start_date"] > started_by] == []


def _field_values(node: Any, fields: set[str], found: list[Any] | None = None) -> list[Any]:
    """Every value held under one of ``fields`` anywhere in ``node``; a list value is flattened."""
    found = [] if found is None else found
    if isinstance(node, list):
        for value in node:
            _field_values(value, fields, found)
    elif isinstance(node, dict):
        for key, value in node.items():
            if key in fields:
                found.extend(value if isinstance(value, list) else [value])
            else:
                _field_values(value, fields, found)
    return found


def test_the_synthetic_recording_is_reproducible(
    tmp_path: Path, record_synthetic_scenario: Callable, stamped_timestamps_normalized: Callable
) -> None:
    """Recording the NFL mid-slate scenario twice gives the same files."""
    first, second = tmp_path / "first", tmp_path / "second"
    record_synthetic_scenario(first)
    record_synthetic_scenario(second)

    assert [path.name for path in _files(first)] == [path.name for path in _files(second)]
    for path in _files(first):
        if path.name == "payload.json":
            # The payload's stamped timestamps come from the wall clock at recording time.
            pair = [stamped_timestamps_normalized(json.loads(p.read_text())) for p in (path, second / path.name)]
        else:
            pair = [path.read_bytes(), (second / path.name).read_bytes()]
        assert pair[0] == pair[1], path.name


def test_scrub_drops_secret_keys_and_replaces_secret_looking_text() -> None:
    dirty = {
        "Cookie": "sid=abc",
        "headers": {"Authorization": "Bearer tok123"},
        "note": f"posted to {WEBHOOK} ok",
        "rows": [["a", "Bearer abc.def"], ["ok"], {"api_key": "k"}],
        "score": 3,
    }
    dropped: list[str] = []

    clean = scrub(dirty, dropped)

    assert clean == {
        "headers": {},
        "note": f"posted to {SCRUBBED} ok",
        "rows": [["a", SCRUBBED], ["ok"], {}],
        "score": 3,
    }
    assert dropped == ["Cookie", "headers.Authorization", "rows[2].api_key"]


class _LeakyDk:
    def get_entry(self, draft_group: int, entry_key: str, **_kwargs: Any) -> dict[str, Any]:
        return {"entries": [], "Set-Cookie": "sid=abc", "debug": WEBHOOK}

    def get_leaderboard(self, contest_id: int, **_kwargs: Any) -> dict[str, Any]:
        raise RuntimeError(f"failed posting {WEBHOOK}")


def test_the_recorder_scrubs_what_it_keeps_names_what_it_dropped_and_passes_the_real_result_through(
    tmp_path: Path,
) -> None:
    recorder = RecordingDraftKings(_LeakyDk())  # ty: ignore[invalid-argument-type]

    real = recorder.get_entry(7, "e1", timeout=5, session=None)
    with pytest.raises(RuntimeError, match=r"^failed posting https://discord\.com/api/webhooks/123456/abcdefSECRET$"):
        recorder.get_leaderboard(9)
    write_recording(
        tmp_path,
        Recording(["NFL"], 5, None, CLOCK, [], [], recorder.calls, {}, scrubbed_fields=recorder.scrubbed_fields),
    )

    assert real == {"entries": [], "Set-Cookie": "sid=abc", "debug": WEBHOOK}
    assert_no_secrets(tmp_path)
    back = read_recording(tmp_path)
    assert [(call.method, call.args, call.kwargs, call.value) for call in back.calls] == [
        ("get_entry", [7, "e1"], {}, {"entries": [], "debug": SCRUBBED}),
        ("get_leaderboard", [9], {}, None),
    ]
    assert back.calls[1].error == {"type": "RuntimeError", "message": f"failed posting {SCRUBBED}"}
    assert back.scrubbed_fields == ["get_entry: Set-Cookie"]
    assert _meta(tmp_path)["scrubbed_fields"] == ["get_entry: Set-Cookie"]


class _ChangingDk:
    """A leaderboard that changes between fetches, as a live contest's does."""

    def __init__(self) -> None:
        self.fetches = 0

    def get_leaderboard(self, contest_id: int, **_kwargs: Any) -> dict[str, Any]:
        self.fetches += 1
        return {"fetch": self.fetches}

    def get_contest_detail(self, dk_id: int) -> dict[str, Any]:
        return {"same": True}


def test_the_recorder_reports_repeated_calls_that_got_different_answers(tmp_path: Path) -> None:
    recorder = RecordingDraftKings(_ChangingDk())  # ty: ignore[invalid-argument-type]
    recorder.get_leaderboard(9)
    recorder.get_leaderboard(9, timeout=5)
    recorder.get_contest_detail(4)
    recorder.get_contest_detail(4)

    write_recording(tmp_path, Recording(["NFL"], 5, None, CLOCK, [], [], recorder.calls, {}))

    assert _meta(tmp_path)["divergent_duplicates"] == {
        "count": 1,
        "keys": [match_key("get_leaderboard", (9,), {})],
    }


def test_a_call_is_matched_by_its_data_not_its_timeout_session_or_local_paths() -> None:
    assert match_key("get_entry", (1, "e"), {"timeout": 5, "session": object()}) == match_key("get_entry", (1, "e"), {})
    assert match_key("download_salary_csv", ("NFL", 2, "/tmp/a.csv"), {}) == match_key(
        "download_salary_csv", ("NFL", 2, "/elsewhere/b.csv"), {}
    )
    assert match_key("download_contest_rows", (3,), {"contest_dir": "/x"}) == match_key(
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
    assert _meta(tmp_path)["calls"][1]["standings_file"] is None


def test_contest_rows_leave_out_the_updated_at_bookkeeping_column():
    # The Pi's contests table (dfs_common schema) stamps updated_at on every write; a replay can't reproduce it.
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE contests (dk_id INTEGER, sport TEXT, status TEXT, updated_at TEXT)")
    conn.execute("INSERT INTO contests VALUES (2, 'NBA', 'LIVE', '2026-12-13 00:10:22')")
    conn.execute("INSERT INTO contests VALUES (1, 'NBA', 'LIVE', '2026-12-13 00:09:01')")
    conn.execute("INSERT INTO contests VALUES (3, 'NFL', 'LIVE', '2026-12-13 00:08:00')")

    assert read_contest_rows(conn, ["NBA"]) == [
        {"dk_id": 1, "sport": "NBA", "status": "LIVE"},
        {"dk_id": 2, "sport": "NBA", "status": "LIVE"},
    ]


class _PairDk:
    def get_entries(self, draft_group: int, entry_keys: list[str], **_kwargs: Any) -> dict[str, Any]:
        return {"entries": [{"entryKey": key} for key in reversed(entry_keys)]}


def test_a_paired_request_is_recorded_as_one_get_entry_per_entry() -> None:
    recorder = RecordingDraftKings(_PairDk())  # ty: ignore[invalid-argument-type]

    recorder.get_entries(7, ["e1", "e2"], timeout=5)

    assert {(call.method, tuple(call.args), call.value["entries"][0]["entryKey"]) for call in recorder.calls} == {
        ("get_entry", (7, "e1"), "e1"),
        ("get_entry", (7, "e2"), "e2"),
    }
