"""Publish ``results/replay/<contest_id>.json`` for each completed contest that has none.

No state is kept: a contest is done when its file exists. A contest is built only from snapshots that were all
read, so a failed read publishes nothing and the next run tries again.
"""

from __future__ import annotations

import datetime
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from dk_results.contest_replay.assemble import build_replay
from dk_results.contest_replay.discovery import Found, discover, read_index
from dk_results.contest_replay.timeline import Timeline, parse_time
from dk_results.feed.object_store import ObjectStore
from dk_results.feed.recent_results import RECENT_KEY

logger = logging.getLogger(__name__)

WINDOW = datetime.timedelta(days=30)
# Extra manifest days before the window, so a contest at its edge keeps its first snapshots (golf runs four days).
LEAD = datetime.timedelta(days=7)
# How long a contest waits after completing: for its final snapshot, and for one not in results/recent.json, for
# that file to list it.
SETTLE = datetime.timedelta(hours=1)
SETTLE_UNLISTED = datetime.timedelta(hours=24)
# A contest nothing reports completed (the feed switched away from it) is taken as over once unseen this long.
UNSEEN = datetime.timedelta(days=5)
MAX_CONTESTS_PER_RUN = 5
MAX_ATTEMPTS_PER_RUN = 20
BATCH = 5


class ReplayStore(ObjectStore, Protocol):
    def put_compact_json(self, key: str, body: dict[str, Any]) -> None: ...


def replay_key(contest_id: str) -> str:
    return f"results/replay/{contest_id}.json"


def compact_json(body: dict[str, Any]) -> str:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), allow_nan=False)


@dataclass(frozen=True)
class Built:
    """One replay built this run. ``unfinished_pct`` is the share of players not final at the last step."""

    contest_id: str
    sport: str
    ends_final: bool
    steps: int
    snapshots: int
    size_bytes: int
    unfinished_pct: float | None
    last_step_at: str
    completed_at: str | None


@dataclass
class Report:
    found: int = 0
    already_published: int = 0
    waiting: int = 0
    built: list[Built] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Candidate:
    found: Found
    completed_at: str | None
    entry_count: int | None

    @property
    def contest_id(self) -> str:
        return self.found.sighting.contest_id


def _recent_contests(store: ObjectStore) -> dict[str, dict[str, Any]]:
    body = store.get_json(RECENT_KEY) or {}
    return {str(contest["contest_id"]): contest for contest in body.get("contests", [])}


def _candidate(
    item: Found, recent: dict[str, dict[str, Any]], completed_at_of: Callable[[str], str | None]
) -> tuple[datetime.datetime, datetime.timedelta, _Candidate]:
    """(when the contest ended, how long after that it waits, the candidate)."""
    sighting = item.sighting
    listed = recent.get(sighting.contest_id)
    completed_at = sighting.completed_at or (listed or {}).get("completed_at") or completed_at_of(sighting.contest_id)
    if completed_at is None:
        wait = UNSEEN
    else:
        wait = SETTLE if listed else SETTLE_UNLISTED
    candidate = _Candidate(item, completed_at, (listed or {}).get("entry_count"))
    return parse_time(completed_at or item.last_seen), wait, candidate


def _candidates(
    found: list[Found],
    recent: dict[str, dict[str, Any]],
    completed_at_of: Callable[[str], str | None],
    now: datetime.datetime,
    report: Report,
) -> list[_Candidate]:
    """The contests in the window that are over, newest first; counts the ones still waiting."""
    ready: list[tuple[datetime.datetime, str, _Candidate]] = []
    for item in found:
        ended, wait, candidate = _candidate(item, recent, completed_at_of)
        if item.sighting.cancelled or ended <= now - WINDOW:
            continue
        report.found += 1
        if ended > now - wait:
            report.waiting += 1
        else:
            ready.append((ended, candidate.contest_id, candidate))
    return [candidate for _, _, candidate in sorted(ready, key=lambda r: r[:2], reverse=True)]


def _read(store: ObjectStore, path: str) -> dict[str, Any] | None:
    """The snapshot at ``path``; None, with a warning, when it cannot be read or is absent."""
    try:
        snapshot = store.get_json(path)
        if snapshot is None:
            raise ValueError("listed in its manifest but absent")
    except Exception:
        logger.warning("contest_replay could not read %s", path, exc_info=True)
        return None
    return snapshot


def _add(timelines: dict[str, Timeline], contest_id: str, snapshot: dict[str, Any] | None, path: str) -> None:
    """Add ``snapshot`` to the contest's timeline; drop the timeline when the snapshot is unreadable or bad."""
    if snapshot is None:
        del timelines[contest_id]
        return
    try:
        timelines[contest_id].add(snapshot)
    except Exception:
        logger.warning("contest_replay contest_id=%s bad snapshot %s", contest_id, path, exc_info=True)
        del timelines[contest_id]


def _timelines(store: ObjectStore, batch: list[_Candidate]) -> dict[str, Timeline]:
    """Each contest's timeline, reading each snapshot once; a contest with an unreadable snapshot is left out."""
    timelines = {candidate.contest_id: Timeline(candidate.contest_id) for candidate in batch}
    wanted: dict[tuple[str, str], list[str]] = {}
    for candidate in batch:
        for entry in candidate.found.window:
            wanted.setdefault((entry.at, entry.path), []).append(candidate.contest_id)
    for (_, path), contest_ids in sorted(wanted.items()):
        live = [i for i in contest_ids if i in timelines and not timelines[i].ends_final]
        if live:
            snapshot = _read(store, path)
            for contest_id in live:
                _add(timelines, contest_id, snapshot, path)
    return timelines


def _built(timeline: Timeline, document: dict[str, Any]) -> Built:
    statuses = [state.status for state in timeline.steps[-1].players.values() if state.status]
    return Built(
        contest_id=timeline.contest_id,
        sport=timeline.sport,
        ends_final=timeline.ends_final,
        steps=len(document["steps"]),
        snapshots=len(timeline.steps),
        size_bytes=len(compact_json(document).encode("utf-8")),
        unfinished_pct=round(100 * sum(s != "final" for s in statuses) / len(statuses), 1) if statuses else None,
        last_step_at=timeline.steps[-1].at,
        completed_at=document["completed_at"],
    )


def _publish_one(store: ReplayStore, candidate: _Candidate, timeline: Timeline | None, dry_run: bool) -> Built | None:
    try:
        if timeline is None or not timeline.steps:
            return None
        document = build_replay(timeline, completed_at=candidate.completed_at, entry_count=candidate.entry_count)
        if not dry_run:
            store.put_compact_json(replay_key(candidate.contest_id), document)
        return _built(timeline, document)
    except Exception:
        logger.exception("contest_replay contest_id=%s failed", candidate.contest_id)
        return None


def _pending(store: ObjectStore, candidates: list[_Candidate], report: Report) -> list[_Candidate]:
    """The candidates with no file yet; one whose file cannot be looked up is reported as failed."""
    pending = []
    for candidate in candidates:
        try:
            exists = store.get_json(replay_key(candidate.contest_id)) is not None
        except Exception:
            logger.warning("contest_replay contest_id=%s lookup failed", candidate.contest_id, exc_info=True)
            report.failed.append(candidate.contest_id)
            continue
        if exists:
            report.already_published += 1
        else:
            pending.append(candidate)
    return pending


def publish_replays(
    store: ReplayStore,
    completed_at_of: Callable[[str], str | None],
    now: datetime.datetime,
    *,
    dry_run: bool = False,
    limit: int | None = MAX_CONTESTS_PER_RUN,
    max_attempts: int | None = MAX_ATTEMPTS_PER_RUN,
) -> Report:
    """Build, and unless ``dry_run`` upload, up to ``limit`` missing replays from at most ``max_attempts`` tries.

    ``completed_at_of`` gives a contest's ``completed_at`` from the contest database, or None. A failed manifest
    or ``results/recent.json`` read raises: the run cannot tell what is complete.
    """
    report = Report()
    index = read_index(store, (now - WINDOW - LEAD).date(), now.date())
    candidates = _candidates(discover(store, index), _recent_contests(store), completed_at_of, now, report)
    pending = _pending(store, candidates, report)[:max_attempts]
    for start in range(0, len(pending), BATCH):
        if limit is not None and len(report.built) >= limit:
            break
        batch = pending[start : start + BATCH]
        if limit is not None:
            batch = batch[: limit - len(report.built)]
        timelines = _timelines(store, batch)
        for candidate in batch:
            built = _publish_one(store, candidate, timelines.get(candidate.contest_id), dry_run)
            if built is None:
                report.failed.append(candidate.contest_id)
            else:
                report.built.append(built)
    return report
