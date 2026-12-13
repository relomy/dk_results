"""A DraftKings port that serves a recording, and the rest of a replay's fakes."""

from __future__ import annotations

import copy
from collections import Counter
from pathlib import Path
from typing import Any

import requests

from dk_results.feed.dk_recording import RecordedCall, match_key
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.sheets.no_sheet import NoSheet


class UnrecordedCall(BaseException):
    """A call the recording does not hold. A BaseException, so no ``except Exception`` in the feed hides it."""


class RecordedError(Exception):
    """The error the recorded call raised."""


class ReplayDraftKings:
    """Serves ``DkPort`` and ``SnapshotDkPort`` calls from a recording; any call it lacks fails loudly.

    A call made again with the same arguments gets the next recorded response, then the last one again.
    """

    def __init__(self, calls: list[RecordedCall]) -> None:
        self._recorded: dict[str, list[RecordedCall]] = {}
        for call in calls:
            self._recorded.setdefault(call.key, []).append(call)
        self._served: Counter[str] = Counter()
        self.served_keys: list[str] = []

    def _serve(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> RecordedCall:
        key = match_key(method, args, kwargs)
        responses = self._recorded.get(key)
        if not responses:
            raise UnrecordedCall(f"not in the recording: {key}")
        call = responses[min(self._served[key], len(responses) - 1)]
        self._served[key] += 1
        self.served_keys.append(key)
        if call.error:
            raise RecordedError(f"{call.error['type']}: {call.error['message']}")
        return call

    def get_contest_detail(self, dk_id: int) -> dict[str, Any]:
        return copy.deepcopy(self._serve("get_contest_detail", (dk_id,), {}).value)

    def get_draftables(self, draft_group: int, timeout: int | None = None) -> dict[str, Any]:
        return copy.deepcopy(self._serve("get_draftables", (draft_group,), {"timeout": timeout}).value)

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        return copy.deepcopy(self._serve("get_leaderboard", (contest_id,), {"timeout": timeout}).value)

    def get_entry(
        self,
        draft_group: int,
        entry_key: str,
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        return copy.deepcopy(self._serve("get_entry", (draft_group, entry_key), {"timeout": timeout}).value)

    def clone_auth_to(self, target_session: requests.Session) -> None:
        self._serve("clone_auth_to", (target_session,), {})

    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        call = self._serve("download_salary_csv", (sport, draft_group, filename), {})
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
        Path(filename).write_bytes(call.salary_csv or b"")

    def download_contest_rows(
        self,
        contest_id: int,
        *,
        timeout: int = 30,
        cookies_dump_file: str | None = None,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None:
        rows = self._serve("download_contest_rows", (contest_id,), {"timeout": timeout}).standings_rows
        return copy.deepcopy(rows)


class FakeSheet(NoSheet):
    """A sheet that takes every write and keeps none; it stands in for a sport with a tab."""

    def write_vip_lineups(self, lineups, /):
        return True


class FakeSender:
    """A Discord sender that keeps its messages instead of posting them."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_message(self, message: str) -> None:
        self.messages.append(message)


def seeded_contest_db(path: Path, rows: list[dict[str, Any]]) -> ContestDatabase:
    """A contest DB at ``path`` holding exactly the recorded ``contests`` rows."""
    db = ContestDatabase(str(path))
    db.ensure_schema()
    for row in rows:
        columns = ", ".join(f'"{name}"' for name in row)
        marks = ", ".join("?" for _ in row)
        db.conn.execute(f"INSERT INTO contests ({columns}) VALUES ({marks})", list(row.values()))
    db.conn.commit()
    return db
