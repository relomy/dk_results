"""Ask DraftKings for entries' lineups, two per request where allowed, and count what was asked.

Every answer has the shape of the single-entry response, ``{"entries": [entry]}``, whichever way it was asked.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any, Protocol

import requests

logger = logging.getLogger(__name__)

PAIR = 2
_TRANSIENT = (requests.Timeout, requests.ConnectionError)


class EntryPort(Protocol):
    def get_entry(
        self, draft_group: int, entry_key: str, *, timeout: int | None = None, session: requests.Session | None = None
    ) -> dict[str, Any]: ...
    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]: ...
    def clone_auth_to(self, target_session: requests.Session) -> None: ...


class IncompletePairError(RuntimeError):
    """A paired request's answer lacked the roster of an entry it was asked for."""


@dataclass
class RequestCounts:
    """``asked`` and ``returned`` count entries; ``failures`` counts requests."""

    requests: int = 0
    asked: int = 0
    returned: int = 0
    failures: int = 0


def describe_error(error: Exception) -> str:
    """The error's type and HTTP status only: its message can carry the URL, which names the entries."""
    status = getattr(getattr(error, "response", None), "status_code", None)
    name = type(error).__name__
    return name if status is None else f"{name}:{status}"


def _has_roster(entry: Any) -> bool:
    return isinstance(entry, dict) and bool((entry.get("roster") or {}).get("scorecards"))


class EntryRequests:
    """One contest's lineup requests in one run.

    With ``paired``, ``chunks`` groups entries in twos (an odd one out goes singly). The first pair that fails
    turns pairing off for the rest of this object. The first pair DraftKings rejects or answers wrongly also
    calls ``on_pair_failure``, once; a timeout or a dropped connection says nothing about pairs and does not.
    """

    def __init__(
        self,
        http: EntryPort,
        draft_group: int,
        *,
        contest_id: int | None = None,
        timeout: int | None = None,
        paired: bool = False,
        on_pair_failure: Callable[[], None] | None = None,
    ) -> None:
        self._http = http
        self._draft_group = draft_group
        self._contest_id = contest_id
        self._timeout = timeout
        self._pair_rejected = False
        self._on_pair_failure = on_pair_failure
        self._lock = threading.Lock()
        self.paired = paired
        self.counts = RequestCounts()

    def chunks(self, entry_keys: Sequence[str]) -> list[list[str]]:
        size = PAIR if self.paired else 1
        return [list(entry_keys[i : i + size]) for i in range(0, len(entry_keys), size)]

    def fetch_all(
        self, entry_keys: Sequence[str], *, max_workers: int
    ) -> Iterator[tuple[str, dict[str, Any] | Exception]]:
        """``fetch`` every chunk concurrently, yielding each entry's answer as it arrives.

        A first pair goes alone, so a server that rejects pairs is sent one of them, not all.
        """
        chunks = self.chunks(entry_keys)
        if self.paired and chunks:
            yield from self.fetch(chunks.pop(0)).items()
        with ThreadPoolExecutor(max_workers=min(max_workers, len(chunks)) or 1) as executor:
            for future in as_completed([executor.submit(self.fetch, chunk) for chunk in chunks]):
                yield from future.result().items()

    def fetch(self, chunk: Sequence[str]) -> dict[str, dict[str, Any] | Exception]:
        """Each entry's payload or error; a pair that fails, or is no longer allowed, is asked for singly."""
        if len(chunk) == PAIR and self.paired:
            # fetch_once counts and logs a failure; the entries are then asked for singly below.
            with contextlib.suppress(Exception):
                return dict(self.fetch_once(chunk))
        answers: dict[str, dict[str, Any] | Exception] = {}
        for key in chunk:
            try:
                answers.update(self.fetch_once([key]))
            except Exception as error:  # noqa: BLE001 (handed to the caller, who reports it)
                answers[key] = error
        return answers

    def fetch_once(self, chunk: Sequence[str]) -> dict[str, dict[str, Any]]:
        """One request for one entry or one pair; raises instead of falling back."""
        with self._lock:
            self.counts.requests += 1
            self.counts.asked += len(chunk)
        try:
            answers = self._pair(chunk) if len(chunk) == PAIR else {chunk[0]: self._single(chunk[0])}
        except Exception as error:
            self._failed(chunk, error)
            raise
        with self._lock:
            self.counts.returned += sum(1 for payload in answers.values() if payload.get("entries"))
        return answers

    def _session(self) -> requests.Session:
        session = requests.Session()
        self._http.clone_auth_to(session)
        return session

    def _single(self, key: str) -> dict[str, Any]:
        return self._http.get_entry(self._draft_group, key, timeout=self._timeout, session=self._session())

    def _pair(self, chunk: Sequence[str]) -> dict[str, dict[str, Any]]:
        payload = self._http.get_entries(self._draft_group, list(chunk), timeout=self._timeout, session=self._session())
        by_key = {str(e.get("entryKey")): e for e in payload.get("entries") or [] if _has_roster(e)}
        if any(key not in by_key for key in chunk):
            raise IncompletePairError("paired answer is missing a roster")
        return {key: {"entries": [by_key[key]]} for key in chunk}

    def _failed(self, chunk: Sequence[str], error: Exception) -> None:
        with self._lock:
            self.counts.failures += 1
            rejected = len(chunk) == PAIR and not isinstance(error, _TRANSIENT)
            report = rejected and not self._pair_rejected
            self._pair_rejected = self._pair_rejected or rejected
            if len(chunk) == PAIR:
                self.paired = False
        logger.warning(
            "lineup_request_failed contest_id=%s draft_group=%s entries=%d error=%s",
            self._contest_id,
            self._draft_group,
            len(chunk),
            describe_error(error),
        )
        if report and self._on_pair_failure is not None:
            self._on_pair_failure()
