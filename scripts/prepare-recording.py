"""Prepare a ``--record-dk`` recording for this public repo: anonymize it, prune it, trim it.

usage: uv run python scripts/prepare-recording.py SRC_DIR DST_DIR KEEP_SINCE

- Every DraftKings username, VIPs included, becomes ``user0001``, ``user0002``, ... in the ``str`` order
  of the originals: the feed breaks rank ties by ``str(username)``, then by entry key, so the order of
  both must survive. Entry keys become ``9000000001``, ... and lineup ids ``8000000001``, ... (ten
  digits, in the originals' order); ``userKey`` ids become made-up numbers. One mapping covers every
  file, the ``get_entry`` calls' arguments and the ``divergent_duplicates`` match keys.
- ``contests.json`` keeps the rows that had started by the recording's clock and are still open or
  started on or after ``KEEP_SINCE`` (``YYYY-MM-DD``). A row not started yet is dropped: the DB's live
  query compares ``start_date`` (Eastern, as the Pi stores it) with the wall clock, so it would go
  live in a later replay. ``upcoming_contests``, which names them, is
  left out of the payload.
- Each ``get_draftables`` draftable keeps only what ``Draftables.from_payload`` parses
  (``domain/draftables.py``); the rest is ~3 MB the feed ignores.

Every other byte is kept. The script fails if any original username (5+ characters) or id survives.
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
from collections.abc import Callable
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dk_results.services.json_stable import to_stable_json

_SUFFIX = re.compile(r"^(?P<base>.*?)(?P<suffix> \(\d+/\d+\))?$")
# DraftKings field -> the kind of identity it holds.
_COLLECTED = {
    "userName": "names",
    "userNameOpponent": "names",
    "userKey": "user_keys",
    "entryKey": "entry_keys",
    "lineupId": "lineups",
    "rosterKey": "lineups",
}
_ENTRY_ID, _ENTRY_NAME = 1, 2  # standings CSV columns: EntryId, EntryName
_HIDDEN_LINEUP = -1  # DraftKings' lineupId for a lineup it does not show
_BOM = b"\xef\xbb\xbf"


def _split_entry_suffix(value: str) -> tuple[str, str]:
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


def _collect_identities(node: Any, found: dict[str, set[str]]) -> None:
    if isinstance(node, list):
        for value in node:
            _collect_identities(value, found)
        return
    if not isinstance(node, dict):
        return
    for key, value in node.items():
        kind = _COLLECTED.get(key)
        if kind is None:
            _collect_identities(value, found)
        elif value not in (None, "", _HIDDEN_LINEUP):
            found[kind].add(_split_entry_suffix(value)[0] if kind == "names" else str(value))


def _numbered(originals: set[str], template: str) -> dict[str, str]:
    return {original: template.format(i) for i, original in enumerate(sorted(originals), 1)}


class _Pseudonyms:
    def __init__(self, found: dict[str, set[str]]) -> None:
        self.names = _numbered(found["names"], "user{:04d}")
        self.user_keys = _numbered(found["user_keys"], "7{:05d}")
        self.entry_keys = _numbered(found["entry_keys"], "9{:09d}")
        self.lineups = _numbered(found["lineups"], "8{:09d}")
        self._by_field: dict[str, Callable[[Any], Any]] = {
            **dict.fromkeys(("userName", "userNameOpponent", "username", "display_name"), self.name),
            "userKey": lambda value: self.user_keys.get(value, value),
            **dict.fromkeys(("entryKey", "entry_key", "vip_entry_key"), self.entry_key),
            "entry_keys": lambda value: [self.entry_key(key) for key in value],
            "lineupId": lambda value: int(self.lineups[str(value)]) if value != _HIDDEN_LINEUP else value,
            "rosterKey": lambda value: self.lineups.get(value, value),
        }

    def name(self, value: Any) -> Any:
        if not isinstance(value, str):
            return value
        base, suffix = _split_entry_suffix(value)
        return self.names[base] + suffix if base in self.names else value

    def entry_key(self, value: Any) -> Any:
        return self.entry_keys.get(value, value)

    def originals(self) -> list[str]:
        return [*self.names, *self.entry_keys, *self.lineups]

    def rewrite(self, node: Any) -> Any:
        if isinstance(node, list):
            return [self.rewrite(value) for value in node]
        if not isinstance(node, dict):
            return node
        return {key: self._rewrite_field(key, value) for key, value in node.items()}

    def _rewrite_field(self, key: str, value: Any) -> Any:
        rewrite = self._by_field.get(key)
        return self.rewrite(value) if rewrite is None else rewrite(value)

    def rewrite_call(self, call: dict[str, Any]) -> dict[str, Any]:
        call = self.rewrite(call)
        if call["method"] == "get_entry":
            draft_group, entry_key = call["args"]
            call["args"] = [draft_group, self.entry_key(entry_key)]
        if call["method"] == "get_draftables":
            call["value"] = _trimmed_draftables(call["value"])
        return call

    def rewrite_match_key(self, key: str) -> str:
        """A ``dk_recording.match_key`` string, with its ``get_entry`` entry key swapped."""
        method, args, kwargs = json.loads(key)
        if method == "get_entry":
            args = [args[0], self.entry_key(args[1])]
        return json.dumps([method, args, kwargs], sort_keys=True, default=str)


def _trimmed_draftables(value: dict[str, Any]) -> dict[str, Any]:
    """Each draftable as only the fields ``Draftables.from_payload`` parses (``domain/draftables.py``)."""
    kept = [
        {
            "competition": {"competitionId": draftable["competition"]["competitionId"]},
            "draftableId": draftable["draftableId"],
            "teamAbbreviation": draftable["teamAbbreviation"],
        }
        for draftable in value["draftables"]
    ]
    return {**value, "draftables": kept}


def _write_standings(src: Path, dst: Path, pseudonyms: _Pseudonyms) -> None:
    raw = src.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    bom = raw.startswith(_BOM)
    rows = _csv_rows(src)
    if _csv_bytes(rows, newline=newline, bom=bom) != raw:
        raise SystemExit(f"{src.name}: the CSV does not round-trip byte for byte; prepare it by hand")
    for row in rows[1:]:
        if len(row) > _ENTRY_NAME:
            row[_ENTRY_ID] = pseudonyms.entry_key(row[_ENTRY_ID])
            row[_ENTRY_NAME] = pseudonyms.name(row[_ENTRY_NAME])
    dst.write_bytes(_csv_bytes(rows, newline=newline, bom=bom))


def _json_text(value: Any) -> str:
    """The recorder's layout (``dk_recording._json_text``)."""
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def _pseudonyms(src: Path, recording: dict[str, Any]) -> _Pseudonyms:
    found: dict[str, set[str]] = {kind: set() for kind in _COLLECTED.values()}
    found["names"].update(recording["vips"])
    _collect_identities(recording["calls"], found)
    found["entry_keys"].update(str(call["args"][1]) for call in recording["calls"] if call["method"] == "get_entry")
    for path in sorted(src.glob("standings_*.csv")):
        rows = [row for row in _csv_rows(path)[1:] if len(row) > _ENTRY_NAME]
        found["names"].update(_split_entry_suffix(row[_ENTRY_NAME])[0] for row in rows)
        found["entry_keys"].update(row[_ENTRY_ID] for row in rows)
    for identities in found.values():
        identities.discard("")
    return _Pseudonyms(found)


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


def _fail_on_survivors(dst: Path, originals: list[str]) -> None:
    text = "\n".join(path.read_bytes().removeprefix(_BOM).decode("utf-8") for path in sorted(dst.iterdir()))
    survivors = [original for original in originals if len(original) >= 5 and original in text]
    if survivors:
        raise SystemExit(f"{len(survivors)} original usernames or ids survive in {dst}; do not commit it")


def prepare(src: Path, dst: Path, keep_since: datetime.date) -> None:
    recording = json.loads((src / "recording.json").read_text(encoding="utf-8"))
    pseudonyms = _pseudonyms(src, recording)
    dst.mkdir(parents=True)
    for path in sorted(src.glob("salary_*.csv")):
        shutil.copyfile(path, dst / path.name)
    for path in sorted(src.glob("standings_*.csv")):
        _write_standings(path, dst / path.name, pseudonyms)
    recording["calls"] = [pseudonyms.rewrite_call(call) for call in recording["calls"]]
    recording["vips"] = [pseudonyms.name(vip) for vip in recording["vips"]]
    duplicates = recording["divergent_duplicates"]
    duplicates["keys"] = [pseudonyms.rewrite_match_key(key) for key in duplicates["keys"]]
    (dst / "recording.json").write_text(_json_text(recording), encoding="utf-8")
    kept = _kept_contests(src, recording["clock"], keep_since)
    (dst / "contests.json").write_text(_json_text(kept), encoding="utf-8")
    payload = json.loads((src / "payload.json").read_text(encoding="utf-8"))
    # Not replayable (not-started rows and saved VIP scans are not kept), and it names VIPs.
    payload.pop("upcoming_contests", None)
    (dst / "payload.json").write_text(to_stable_json(pseudonyms.rewrite(payload)), encoding="utf-8")
    _fail_on_survivors(dst, pseudonyms.originals())
    print(
        f"usernames: {len(pseudonyms.names)}, entry keys: {len(pseudonyms.entry_keys)}, "
        f"lineups: {len(pseudonyms.lineups)}, user keys: {len(pseudonyms.user_keys)}, contest rows kept: {len(kept)}"
    )


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), datetime.date.fromisoformat(sys.argv[3]))
