"""Anonymize a ``--record-dk`` recording for this public repo, and prune its contest rows.

usage: uv run python scripts/anonymize-recording.py SRC_DIR DST_DIR KEEP_SINCE

- Every DraftKings username, VIPs included, becomes ``user0001``, ``user0002``, ... in the ``str`` order
  of the originals: the feed breaks rank ties by ``str(username)``, so that order must survive.
- Every DraftKings ``userKey`` becomes a made-up number.
- ``contests.json`` keeps the rows that had started by the recording's clock and are still open or
  started on or after ``KEEP_SINCE`` (``YYYY-MM-DD``). A row not started yet is dropped: the DB's live
  query compares ``start_date`` (Eastern, as the Pi stores it) with the wall clock, so it would go
  live in a later replay. The feed never reads upcoming rows.

Every other byte is kept. The script fails if any original username of 5+ characters survives.
See ``docs/TESTING.md``, "Recording a feed run".
"""

from __future__ import annotations

import csv
import datetime
import io
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dk_results.services.json_stable import to_stable_json

_SUFFIX = re.compile(r"^(?P<base>.*?)(?P<suffix> \(\d+/\d+\))?$")
_DK_NAME_KEYS = frozenset({"userName", "userNameOpponent"})
_NAME_KEYS = _DK_NAME_KEYS | {"username", "display_name"}
_ENTRY_NAME = 2  # standings CSV column: EntryName
_BOM = b"\xef\xbb\xbf"


def _split(value: str) -> tuple[str, str]:
    """``"name (1/3)"`` -> ``("name", " (1/3)")``; a plain name keeps an empty suffix."""
    match = _SUFFIX.match(value)
    if match is None:  # the pattern matches every string
        raise ValueError(value)
    return match["base"], match["suffix"] or ""


def _csv_rows(path: Path) -> list[list[str]]:
    return list(csv.reader(io.StringIO(path.read_bytes().removeprefix(_BOM).decode("utf-8"), newline="")))


def _csv_bytes(rows: list[list[str]], *, newline: str, bom: bool) -> bytes:
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator=newline).writerows(rows)
    return (_BOM if bom else b"") + out.getvalue().encode("utf-8")


def _collect(node: Any, names: set[str], keys: set[str]) -> None:
    if isinstance(node, list):
        for value in node:
            _collect(value, names, keys)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        if key in _DK_NAME_KEYS and isinstance(value, str) and value:
            names.add(_split(value)[0])
        elif key == "userKey" and isinstance(value, str):
            keys.add(value)
        else:
            _collect(value, names, keys)


class _Pseudonyms:
    def __init__(self, names: set[str], keys: set[str]) -> None:
        self.names = {name: f"user{i:04d}" for i, name in enumerate(sorted(names), 1)}
        self.keys = {key: str(700000 + i) for i, key in enumerate(sorted(keys), 1)}

    def name(self, value: str) -> str:
        base, suffix = _split(value)
        return self.names[base] + suffix if base in self.names else value

    def rewrite(self, node: Any) -> Any:
        if isinstance(node, list):
            return [self.rewrite(value) for value in node]
        if not isinstance(node, dict):
            return node
        return {key: self._field(key, value) for key, value in node.items()}

    def _field(self, key: str, value: Any) -> Any:
        if key in _NAME_KEYS and isinstance(value, str):
            return self.name(value)
        if key == "userKey" and isinstance(value, str):
            return self.keys[value]
        return self.rewrite(value)


def _write_standings(src: Path, dst: Path, pseudonyms: _Pseudonyms) -> None:
    raw = src.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    bom = raw.startswith(_BOM)
    rows = _csv_rows(src)
    if _csv_bytes(rows, newline=newline, bom=bom) != raw:
        raise SystemExit(f"{src.name}: the CSV does not round-trip byte for byte; anonymize it by hand")
    for row in rows[1:]:
        if len(row) > _ENTRY_NAME and row[_ENTRY_NAME]:
            row[_ENTRY_NAME] = pseudonyms.name(row[_ENTRY_NAME])
    dst.write_bytes(_csv_bytes(rows, newline=newline, bom=bom))


def _json_text(value: Any) -> str:
    """The recorder's layout (``dk_recording._json_text``)."""
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _pseudonyms(src: Path, recording: dict[str, Any]) -> _Pseudonyms:
    names, keys = set(recording["vips"]), set()
    _collect(recording["calls"], names, keys)
    for path in sorted(src.glob("standings_*.csv")):
        names.update(_split(row[_ENTRY_NAME])[0] for row in _csv_rows(path)[1:] if len(row) > _ENTRY_NAME)
    names.discard("")
    return _Pseudonyms(names, keys)


def _kept_contests(src: Path, clock: str, keep_since: datetime.date) -> list[dict[str, Any]]:
    recorded_at = datetime.datetime.fromisoformat(clock).astimezone(ZoneInfo("America/New_York"))
    started_by = recorded_at.strftime("%Y-%m-%d %H:%M:%S")
    contests = json.loads((src / "contests.json").read_text(encoding="utf-8"))
    kept = [
        row
        for row in contests
        if row["start_date"] <= started_by and (not row["completed"] or row["start_date"] >= keep_since.isoformat())
    ]
    unstamped = [row["dk_id"] for row in kept if row["completed"] and not row["completed_at"]]
    if unstamped:  # the replay's seeder always stamps completed_at, so it could not reproduce these rows
        raise SystemExit(f"completed rows without completed_at survive the cut: {unstamped}; raise KEEP_SINCE")
    return kept


def _fail_on_survivors(dst: Path, names: dict[str, str]) -> None:
    text = "\n".join(path.read_bytes().removeprefix(_BOM).decode("utf-8") for path in sorted(dst.iterdir()))
    survivors = [name for name in names if len(name) >= 5 and name in text]
    if survivors:
        raise SystemExit(f"{len(survivors)} original usernames survive in {dst}; do not commit it")


def anonymize(src: Path, dst: Path, keep_since: datetime.date) -> None:
    recording = json.loads((src / "recording.json").read_text(encoding="utf-8"))
    pseudonyms = _pseudonyms(src, recording)
    dst.mkdir(parents=True)
    for path in sorted(src.glob("salary_*.csv")):
        shutil.copyfile(path, dst / path.name)
    for path in sorted(src.glob("standings_*.csv")):
        _write_standings(path, dst / path.name, pseudonyms)
    recording["calls"] = pseudonyms.rewrite(recording["calls"])
    recording["vips"] = [pseudonyms.name(vip) for vip in recording["vips"]]
    (dst / "recording.json").write_text(_json_text(recording), encoding="utf-8")
    kept = _kept_contests(src, recording["clock"], keep_since)
    (dst / "contests.json").write_text(_json_text(kept), encoding="utf-8")
    payload = json.loads((src / "payload.json").read_text(encoding="utf-8"))
    (dst / "payload.json").write_text(to_stable_json(pseudonyms.rewrite(payload)), encoding="utf-8")
    _fail_on_survivors(dst, pseudonyms.names)
    print(f"usernames: {len(pseudonyms.names)}, user keys: {len(pseudonyms.keys)}, contest rows kept: {len(kept)}")


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    anonymize(Path(sys.argv[1]), Path(sys.argv[2]), datetime.date.fromisoformat(sys.argv[3]))
