"""Keep a completed contest's DraftKings responses, so the feed downloads them once.

A completed-contest fill (ADR-0015) republishes the same contest every run until the completion
window closes, though DraftKings no longer changes its data. ``CompletedContestCache.wrap`` puts a
per-contest DraftKings port in front of the real one: the first run's calls go through and are saved
(one JSON file per ``dk_id`` under ``<DFS_STATE_DIR>/completed_contests/``); later runs serve them and
call DraftKings only for what is missing. The snapshot is still built from the responses every run.

Only a successful call is saved, and ``commit`` is called only after the sport's section was built, so a
failed fetch leaves nothing behind and the next run tries again. The cache never fails a run: a missing
or unreadable entry is a miss with a warning, and a failed write is logged.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import json
import logging
import os
import tempfile
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import requests
from dfs_common import state

from dk_results.feed.dk_recording import match_key
from dk_results.persistence.contestdatabase import ContestRow, completion_cutoff
from dk_results.services.snapshot_v3.ports import SnapshotDkPort

logger = logging.getLogger(__name__)

CACHE_DIRNAME = "completed_contests"
ENTRY_VERSION = 1


class CompletedContestCache:
    """The saved DraftKings responses of the contests a completed-contest fill selected."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory

    @classmethod
    def from_state_dir(cls) -> CompletedContestCache | None:
        """The cache under ``DFS_STATE_DIR``; None (uncached runs) when no state dir is available."""
        try:
            return cls(state.require_state_dir() / CACHE_DIRNAME)
        except (RuntimeError, OSError):
            logger.warning("completed_cache disabled: no usable state dir", exc_info=True)
            return None

    def _path(self, dk_id: int) -> Path:
        return self._dir / f"{dk_id}.json"

    def purge(self, now: datetime.datetime) -> None:
        """Delete the entries whose contest is past the completion window, any unreadable one, and stray temp files."""
        try:
            if not self._dir.is_dir():
                return
            cutoff = completion_cutoff(now)
            for path in sorted(self._dir.glob("*.json")):
                entry = _read_entry(path)
                if entry is None or str(entry.get("completed_at") or "") <= cutoff:
                    path.unlink(missing_ok=True)
                    logger.info("completed_cache purged %s", path.name)
            for path in sorted(self._dir.glob("*.tmp")):
                path.unlink(missing_ok=True)
                logger.info("completed_cache purged %s", path.name)
        except Exception:
            logger.warning("completed_cache purge failed", exc_info=True)

    def wrap(self, dk: SnapshotDkPort, contest: ContestRow) -> CachedDraftKings:
        """``dk`` for ``contest`` alone, serving its saved responses."""
        entry = _read_entry(self._path(int(contest.dk_id)))
        saved = entry["calls"] if entry is not None else {}
        return CachedDraftKings(self, dk, contest, saved)

    def save(self, contest: ContestRow, calls: dict[str, Any]) -> None:
        """Write ``contest``'s entry atomically (temp file, then rename); a failure is logged, never raised."""
        tmp_name: str | None = None
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            entry = {
                "version": ENTRY_VERSION,
                "dk_id": int(contest.dk_id),
                "completed_at": contest.completed_at,
                "calls": calls,
            }
            with tempfile.NamedTemporaryFile("w", dir=self._dir, suffix=".tmp", delete=False, encoding="utf-8") as fp:
                tmp_name = fp.name
                json.dump(entry, fp)
            os.replace(tmp_name, self._path(int(contest.dk_id)))
        except Exception:
            logger.warning("completed_cache save failed dk_id=%s", contest.dk_id, exc_info=True)
            if tmp_name:
                with contextlib.suppress(OSError):
                    os.unlink(tmp_name)


def _read_entry(path: Path) -> dict[str, Any] | None:
    """The entry at ``path``; None when it is missing, or unreadable (malformed, or another version) with a warning."""
    try:
        entry = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        entry = None
    if not isinstance(entry, dict) or entry.get("version") != ENTRY_VERSION or not isinstance(entry.get("calls"), dict):
        logger.warning("completed_cache entry unreadable, fetching afresh: %s", path)
        return None
    return entry


class CachedDraftKings:
    """``SnapshotDkPort`` for one completed contest: saved responses first, DraftKings for the rest.

    ``commit`` saves what this run fetched on top of what was already saved.
    """

    def __init__(
        self, cache: CompletedContestCache, inner: SnapshotDkPort, contest: ContestRow, saved: dict[str, Any]
    ) -> None:
        self._cache = cache
        self._inner = inner
        self._contest = contest
        self._calls = dict(saved)
        self._fresh = False
        self._served = 0
        self._fetched = 0
        self._lock = threading.Lock()

    def commit(self) -> None:
        """Save the responses, when this run fetched any that were not saved, and log what was served."""
        with self._lock:
            logger.info(
                "completed_cache dk_id=%s served=%d fetched=%d saved=%s",
                self._contest.dk_id,
                self._served,
                self._fetched,
                self._fresh,
            )
            if self._fresh:
                self._cache.save(self._contest, dict(self._calls))
                self._fresh = False

    def _count(self, *, served: int = 0, fetched: int = 0) -> None:
        with self._lock:
            self._served += served
            self._fetched += fetched

    def _remember(self, key: str, stored: dict[str, Any]) -> None:
        with self._lock:
            self._calls[key] = stored
            self._fresh = True

    def _saved_or_fetched(
        self,
        key: str,
        fetch: Callable[[], Any],
        *,
        read: Callable[[dict[str, Any]], Any],
        write: Callable[[Any], dict[str, Any] | None],
    ) -> Any:
        """The saved response for key via read; else fetch(), remembered via write.

        A saved response that read cannot decode is a miss: it logs a warning and fetches afresh,
        and the fresh response replaces it on commit. write returning None remembers nothing.
        """
        stored = self._calls.get(key)
        if stored is not None:
            try:
                served = read(stored)
            except Exception:
                logger.warning(
                    "completed_cache saved call unreadable, fetching afresh: dk_id=%s %s",
                    self._contest.dk_id,
                    key,
                    exc_info=True,
                )
            else:
                self._count(served=1)
                return served
        self._count(fetched=1)
        fetched = fetch()
        if (encoded := write(fetched)) is not None:
            self._remember(key, encoded)
        return fetched

    def _json_call(self, method: str, args: tuple[Any, ...], kwargs: dict[str, Any], fetch: Callable[[], Any]) -> Any:
        return self._saved_or_fetched(
            match_key(method, args, kwargs), fetch, read=lambda stored: stored["value"], write=lambda v: {"value": v}
        )

    def get_contest_detail(self, dk_id: int, /) -> dict[str, Any]:
        """Not cached: only the completed-contest fill's downloads are."""
        return self._inner.get_contest_detail(dk_id)

    def get_draftables(self, draft_group: int, /) -> dict[str, Any]:
        return self._json_call("get_draftables", (draft_group,), {}, lambda: self._inner.get_draftables(draft_group))

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        return self._json_call(
            "get_leaderboard",
            (contest_id,),
            {"timeout": timeout},
            lambda: self._inner.get_leaderboard(contest_id, timeout=timeout),
        )

    def get_entry(
        self,
        draft_group: int,
        entry_key: str,
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        def fetch() -> dict[str, Any]:
            if session is not None:
                self._inner.clone_auth_to(session)
            return self._inner.get_entry(draft_group, entry_key, timeout=timeout, session=session)

        return self._json_call("get_entry", (draft_group, entry_key), {"timeout": timeout, "session": session}, fetch)

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        """Each entry from ``get_entry``, so a completed contest keeps one saved response per entry."""
        payloads = [self.get_entry(draft_group, key, timeout=timeout, session=session) for key in entry_keys]
        return {"entries": [entry for payload in payloads for entry in payload.get("entries") or []]}

    def clone_auth_to(self, target_session: requests.Session) -> None:
        """Deferred to ``get_entry``'s first real call, so a fully saved run authenticates nothing."""

    def download_salary_csv(self, sport: str, draft_group: int, filename: str, /) -> None:
        def read(stored: dict[str, Any]) -> None:
            content = base64.b64decode(stored["salary_b64"], validate=True)
            Path(filename).parent.mkdir(parents=True, exist_ok=True)
            Path(filename).write_bytes(content)

        def write(_fetched: None) -> dict[str, Any]:
            return {"salary_b64": base64.b64encode(Path(filename).read_bytes()).decode("ascii")}

        self._saved_or_fetched(
            match_key("download_salary_csv", (sport, draft_group, filename), {}),
            lambda: self._inner.download_salary_csv(sport, draft_group, filename),
            read=read,
            write=write,
        )

    def download_contest_rows(
        self,
        contest_id: int,
        /,
        *,
        timeout: int = 30,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None:
        def read(stored: dict[str, Any]) -> list[list[str]]:
            rows = stored["rows"]
            if not isinstance(rows, list):
                raise TypeError("rows is not a list")
            return rows

        return self._saved_or_fetched(
            match_key("download_contest_rows", (contest_id,), {}),
            lambda: self._inner.download_contest_rows(contest_id, timeout=timeout, contest_dir=contest_dir),
            read=read,
            write=lambda rows: {"rows": [list(row) for row in rows]} if rows else None,
        )
