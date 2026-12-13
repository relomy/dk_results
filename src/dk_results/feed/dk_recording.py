"""Record a feed run's DraftKings traffic, and read a recording back.

``RecordingDraftKings`` wraps the real client and keeps every call the feed makes through ``DkPort``
and ``SnapshotDkPort``: method, arguments and returned value (the salary file and the standings rows
as raw CSVs). ``write_recording`` saves them, with the run's clock, VIP list, contest-DB rows and
resulting payload, as one directory of JSON plus CSVs; ``read_recording`` loads it back. Secrets are
scrubbed on the way out: nothing recorded carries a cookie, auth header or webhook URL.
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dk_results.services.json_stable import to_stable_json

FORMAT_VERSION = 1
RECORDING_FILE = "recording.json"
CONTESTS_FILE = "contests.json"
PAYLOAD_FILE = "payload.json"

SCRUBBED = "<scrubbed>"
_SECRET_KEY = re.compile(r"cookie|authorization|token|secret|passw|webhook|api[_-]?key|bearer", re.IGNORECASE)
_SECRET_TEXT = re.compile(
    r"https?://[^\s\"']*webhooks?/[^\s\"']+|\bBearer\s+[A-Za-z0-9._~+/=-]+|\b(?:set-)?cookie\s*[:=]\s*[^\s\"']+",
    re.IGNORECASE,
)
# Arguments that name this machine or one connection, not the DraftKings data asked for.
_UNMATCHED_KWARGS = frozenset({"timeout", "session", "cookies_dump_file", "contest_dir"})


def scrub(value: Any) -> Any:
    """``value`` without secret-named keys, and with secret-looking text replaced by ``SCRUBBED``."""
    if isinstance(value, Mapping):
        return {k: scrub(v) for k, v in value.items() if not _SECRET_KEY.search(str(k))}
    if isinstance(value, list | tuple):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        return _SECRET_TEXT.sub(SCRUBBED, value)
    return value


def _data_args(method: str, args: tuple[Any, ...]) -> list[Any]:
    """The positional arguments that pick the data: not a session, not the salary file's local path."""
    if method == "clone_auth_to":
        return []
    if method == "download_salary_csv":
        return list(args[:2])
    return list(args)


def match_key(method: str, args: tuple[Any, ...], kwargs: Mapping[str, Any]) -> str:
    """What identifies a call in a recording: the method and the arguments that pick the data.

    Timeouts, the connection session and local file paths are left out.
    """
    kept_kwargs = {k: v for k, v in kwargs.items() if k not in _UNMATCHED_KWARGS}
    return json.dumps([method, _data_args(method, args), kept_kwargs], sort_keys=True, default=str)


@dataclass(frozen=True)
class RecordedCall:
    """One DraftKings call and what it produced: a value, salary bytes, standings rows or an error."""

    method: str
    args: list[Any]
    kwargs: dict[str, Any]
    value: Any = None
    salary_csv: bytes | None = None
    standings_rows: list[list[str]] | None = None
    error: dict[str, str] | None = None

    @property
    def key(self) -> str:
        return match_key(self.method, tuple(self.args), self.kwargs)


@dataclass(frozen=True)
class Recording:
    sports: list[str]
    standings_limit: int
    producer_commit: str | None
    clock: datetime.datetime
    vips: list[str]
    contests: list[dict[str, Any]]
    calls: list[RecordedCall]
    payload: dict[str, Any]


@dataclass
class RecordedClock:
    """The collector's clock, passed through, remembering the first value it gave."""

    inner: Callable[[], datetime.datetime]
    first: datetime.datetime | None = field(default=None)

    def __call__(self) -> datetime.datetime:
        value = self.inner()
        if self.first is None:
            self.first = value
        return value


class RecordingDraftKings:
    """The real DraftKings client, passed through, keeping every call it serves."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._lock = threading.Lock()
        self.calls: list[RecordedCall] = []

    def _record(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], **outcome: Any) -> None:
        shown_args = _data_args(method, args)
        shown_kwargs = {k: v for k, v in kwargs.items() if k not in _UNMATCHED_KWARGS}
        with self._lock:
            self.calls.append(RecordedCall(method, shown_args, shown_kwargs, **outcome))

    def _call(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], outcome: Callable[[Any], dict]) -> Any:
        try:
            result = getattr(self._inner, method)(*args, **kwargs)
        except Exception as exc:
            self._record(method, args, kwargs, error={"type": type(exc).__name__, "message": scrub(str(exc))})
            raise
        self._record(method, args, kwargs, **outcome(result))
        return result

    def get_contest_detail(self, dk_id: int, /) -> dict[str, Any]:
        return self._call("get_contest_detail", (dk_id,), {}, lambda r: {"value": scrub(r)})

    def get_draftables(self, draft_group: int, /, **kwargs: Any) -> dict[str, Any]:
        return self._call("get_draftables", (draft_group,), kwargs, lambda r: {"value": scrub(r)})

    def get_leaderboard(self, contest_id: int, /, **kwargs: Any) -> dict[str, Any]:
        return self._call("get_leaderboard", (contest_id,), kwargs, lambda r: {"value": scrub(r)})

    def get_entry(self, draft_group: int, entry_key: str, /, **kwargs: Any) -> dict[str, Any]:
        return self._call("get_entry", (draft_group, entry_key), kwargs, lambda r: {"value": scrub(r)})

    def clone_auth_to(self, target_session: Any) -> None:
        self._call("clone_auth_to", (target_session,), {}, lambda _r: {})

    def download_salary_csv(self, sport: str, draft_group: int, filename: str, /) -> None:
        self._call(
            "download_salary_csv",
            (sport, draft_group, filename),
            {},
            lambda _r: {"salary_csv": Path(filename).read_bytes()},
        )

    def download_contest_rows(self, contest_id: int, /, **kwargs: Any) -> list[list[str]] | None:
        return self._call(
            "download_contest_rows",
            (contest_id,),
            kwargs,
            lambda rows: {"standings_rows": None if rows is None else [list(row) for row in rows]},
        )


def _rows_to_csv(rows: list[list[str]]) -> str:
    buffer = io.StringIO(newline="")
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    return buffer.getvalue()


def _json_text(value: Any) -> str:
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def write_recording(out_dir: Path, recording: Recording) -> None:
    """Save ``recording`` into ``out_dir`` (created if needed), replacing any recording already there."""
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in (*out_dir.glob("salary_*.csv"), *out_dir.glob("standings_*.csv")):
        old.unlink()
    entries: list[dict[str, Any]] = []
    for index, call in enumerate(recording.calls, start=1):
        entry: dict[str, Any] = {"method": call.method, "args": call.args, "kwargs": call.kwargs}
        if call.error is not None:
            entry["error"] = call.error
        elif call.salary_csv is not None:
            entry["salary_file"] = f"salary_{index:04d}.csv"
            (out_dir / entry["salary_file"]).write_bytes(call.salary_csv)
        elif call.method == "download_contest_rows":
            if call.standings_rows is not None:
                entry["standings_file"] = f"standings_{index:04d}.csv"
                (out_dir / entry["standings_file"]).write_text(
                    _rows_to_csv(call.standings_rows), encoding="utf-8", newline=""
                )
            else:
                entry["standings_file"] = None
        elif call.value is not None:
            entry["value"] = call.value
        entries.append(entry)
    meta = {
        "format_version": FORMAT_VERSION,
        "sports": recording.sports,
        "standings_limit": recording.standings_limit,
        "producer_commit": recording.producer_commit,
        "clock": recording.clock.isoformat(),
        "vips": recording.vips,
        "calls": entries,
    }
    (out_dir / RECORDING_FILE).write_text(_json_text(meta), encoding="utf-8")
    (out_dir / CONTESTS_FILE).write_text(_json_text(recording.contests), encoding="utf-8")
    (out_dir / PAYLOAD_FILE).write_text(to_stable_json(recording.payload), encoding="utf-8")


def read_recording(directory: Path) -> Recording:
    """Load the recording saved in ``directory``."""
    meta = json.loads((directory / RECORDING_FILE).read_text(encoding="utf-8"))
    if meta["format_version"] != FORMAT_VERSION:
        raise ValueError(f"unsupported recording format {meta['format_version']}")
    calls = []
    for entry in meta["calls"]:
        salary = entry.get("salary_file")
        standings = entry.get("standings_file")
        rows: list[list[str]] | None = None
        if standings:
            with open(directory / standings, encoding="utf-8", newline="") as handle:
                rows = list(csv.reader(handle))
        calls.append(
            RecordedCall(
                entry["method"],
                entry["args"],
                entry["kwargs"],
                value=entry.get("value"),
                salary_csv=(directory / salary).read_bytes() if salary else None,
                standings_rows=rows,
                error=entry.get("error"),
            )
        )
    return Recording(
        sports=meta["sports"],
        standings_limit=meta["standings_limit"],
        producer_commit=meta["producer_commit"],
        clock=datetime.datetime.fromisoformat(meta["clock"]),
        vips=meta["vips"],
        contests=json.loads((directory / CONTESTS_FILE).read_text(encoding="utf-8")),
        calls=calls,
        payload=json.loads((directory / PAYLOAD_FILE).read_text(encoding="utf-8")),
    )


def read_contest_rows(conn: Any, sport_names: list[str]) -> list[dict[str, Any]]:
    """Every ``contests`` row for ``sport_names``, as column -> value, ordered by ``dk_id``."""
    if not sport_names:
        return []
    marks = ", ".join("?" for _ in sport_names)
    cur = conn.execute(f"SELECT * FROM contests WHERE sport IN ({marks}) ORDER BY dk_id", sport_names)
    columns = [col[0] for col in cur.description]
    return [dict(zip(columns, row, strict=True)) for row in cur.fetchall()]
