"""A DraftKings port that serves a recording."""

from __future__ import annotations

import copy
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import requests

from dk_results.feed.dk_recording import RecordedCall, match_key


class UnrecordedCall(BaseException):
    """A call the recording does not hold. A BaseException, so no ``except Exception`` in the feed hides it."""


class RecordedError(Exception):
    """The error the recorded call raised."""


class ReplayDraftKings:
    """Serves ``DkPort`` and ``SnapshotDkPort`` calls from a recording; any call it lacks fails loudly.

    Every call with the same match key gets that key's LAST recorded response, however often it is
    made and in whatever order. A feed run once fetched each sport twice (the processor for the sheet,
    then the collector for the snapshot) and built the snapshot from the second, last fetch; since
    relomy/dk_results#398 there is one fetch. Serving the last response replays the payload's own data
    either way, so the replay does not depend on how many times, or in what order, the build calls.
    """

    def __init__(self, calls: list[RecordedCall]) -> None:
        # Later calls overwrite earlier ones: the last recorded response per key wins.
        self._last: dict[str, RecordedCall] = {call.key: call for call in calls}

    def _serve(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> RecordedCall:
        key = match_key(method, args, kwargs)
        call = self._last.get(key)
        if call is None:
            raise UnrecordedCall(f"not in the recording: {key}")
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

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        """A pair is served from the recorded single-entry responses, which is how the recorder keeps it."""
        payloads = [self.get_entry(draft_group, key, timeout=timeout) for key in entry_keys]
        return {"entries": [entry for payload in payloads for entry in payload["entries"]]}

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
        contest_dir: str | None = None,
    ) -> list[list[str]] | None:
        rows = self._serve("download_contest_rows", (contest_id,), {"timeout": timeout}).standings_rows
        return copy.deepcopy(rows)
