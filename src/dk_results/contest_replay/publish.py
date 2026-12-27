"""Publish ``results/replay/<contest_id>.json`` for each completed contest that has none.

No state is kept: a contest is done when its file exists. A contest is built only from snapshots that were all
read, so a failed read publishes nothing and the next run tries again.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from dk_results.contest_replay.assemble import build_replay
from dk_results.contest_replay.discovery import (
    Entry,
    Found,
    began_before,
    discover,
    drop_expired,
    read_index,
    window,
)
from dk_results.contest_replay.timeline import Timeline, parse_time
from dk_results.feed.object_store import ObjectStore
from dk_results.feed.recent_results import RECENT_KEY
from dk_results.persistence.completed_contests import COMPLETION_WINDOW
from dk_results.services.json_stable import to_compact_json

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
# Stored snapshots, about an hour of them, below which a contest gets no replay.
MIN_STEPS = 12


@dataclass(frozen=True)
class ContestRecord:
    """What the contest database says about a contest."""

    completed_at: str | None = None
    cancelled: bool = False


class ReplayStore(ObjectStore, Protocol):
    def put_compact_json(self, key: str, body: dict[str, Any]) -> None: ...


def replay_key(contest_id: str) -> str:
    return f"results/replay/{contest_id}.json"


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
    start_delay_min: int
    completed_at: str | None


@dataclass
class Report:
    found: int = 0
    already_published: int = 0
    waiting: int = 0
    unread_samples: int = 0
    start_expired: int = 0
    too_short: int = 0
    built: list[Built] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _Candidate:
    found: Found
    completed_at: str | None
    entry_count: int | None
    window: tuple[Entry, ...] = ()

    @property
    def contest_id(self) -> str:
        return self.found.sighting.contest_id


def _recent_contests(store: ObjectStore) -> dict[str, dict[str, Any]]:
    body = store.get_json(RECENT_KEY) or {}
    return {str(contest["contest_id"]): contest for contest in body.get("contests", [])}


def _candidate(
    item: Found, index: list[Entry], recent: dict[str, dict[str, Any]], record_of: Callable[[str], ContestRecord]
) -> tuple[datetime.datetime, datetime.timedelta, _Candidate] | None:
    """(when the contest ended, how long after that it waits, the candidate), None for a cancelled contest."""
    sighting = item.sighting
    record = record_of(sighting.contest_id)
    if sighting.cancelled or record.cancelled:
        return None
    listed = recent.get(sighting.contest_id)
    completed_at = sighting.completed_at or (listed or {}).get("completed_at") or record.completed_at
    if completed_at is None:
        wait = UNSEEN
    else:
        wait = SETTLE if listed else SETTLE_UNLISTED
    candidate = _Candidate(item, completed_at, (listed or {}).get("entry_count"), window(index, item, completed_at))
    return parse_time(completed_at or item.last_seen), wait, candidate


def _candidates(
    found: list[Found],
    index: list[Entry],
    recent: dict[str, dict[str, Any]],
    record_of: Callable[[str], ContestRecord],
    now: datetime.datetime,
    report: Report,
) -> list[_Candidate]:
    """The contests in the window that are over, newest first; counts the ones still waiting."""
    ready: list[tuple[datetime.datetime, str, _Candidate]] = []
    for item in found:
        timed = _candidate(item, index, recent, record_of)
        if timed is None or timed[0] <= now - WINDOW:
            continue
        ended, wait, candidate = timed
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


def _wanted(batch: list[_Candidate]) -> list[tuple[str, list[str]]]:
    """(snapshot path, the contests it may show), oldest first."""
    wanted: dict[tuple[str, str], list[str]] = {}
    for candidate in batch:
        for entry in candidate.window:
            wanted.setdefault((entry.at, entry.path), []).append(candidate.contest_id)
    return [(path, contest_ids) for (_, path), contest_ids in sorted(wanted.items())]


def _timelines(store: ObjectStore, batch: list[_Candidate]) -> dict[str, Timeline]:
    """Each contest's timeline, reading each snapshot once; a contest with an unreadable snapshot is left out."""
    timelines = {candidate.contest_id: Timeline(candidate.contest_id) for candidate in batch}
    for path, contest_ids in _wanted(batch):
        live = [i for i in contest_ids if i in timelines and not timelines[i].complete]
        if live:
            snapshot = _read(store, path)
            for contest_id in live:
                _add(timelines, contest_id, snapshot, path)
    for timeline in timelines.values():
        timeline.finish()
    return timelines


def _built(timeline: Timeline, document: dict[str, Any]) -> Built:
    statuses = [state.status for state in timeline.steps[-1].players.values() if state.status]
    return Built(
        contest_id=timeline.contest_id,
        sport=timeline.sport,
        ends_final=timeline.ends_final,
        steps=len(document["steps"]),
        snapshots=len(timeline.steps),
        size_bytes=len(to_compact_json(document).encode("utf-8")),
        unfinished_pct=round(100 * sum(s != "final" for s in statuses) / len(statuses), 1) if statuses else None,
        last_step_at=timeline.steps[-1].at,
        completed_at=document["completed_at"],
        start_delay_min=round(
            (parse_time(document["steps"][0]["at"]) - parse_time(document["start_time"])).total_seconds() / 60
        ),
    )


def _may_still_end_final(candidate: _Candidate, timeline: Timeline, now: datetime.datetime) -> bool:
    """Whether the completed-contest fill can still publish the final snapshot this timeline lacks."""
    if timeline.complete or candidate.completed_at is None:
        return False
    return now < parse_time(candidate.completed_at) + COMPLETION_WINDOW


def _publish_one(
    store: ReplayStore,
    candidate: _Candidate,
    timeline: Timeline | None,
    now: datetime.datetime,
    dry_run: bool,
    min_steps: int,
    report: Report,
) -> None:
    """Build and publish one replay, noting in ``report`` what became of the contest."""
    try:
        if timeline is None or not timeline.steps:
            report.failed.append(candidate.contest_id)
        elif _may_still_end_final(candidate, timeline, now):
            report.waiting += 1
        elif len(timeline.steps) < min_steps:
            logger.info("contest_replay contest_id=%s too_short steps=%d", candidate.contest_id, len(timeline.steps))
            report.too_short += 1
        else:
            document = build_replay(timeline, completed_at=candidate.completed_at, entry_count=candidate.entry_count)
            if not dry_run:
                store.put_compact_json(replay_key(candidate.contest_id), document)
            report.built.append(_built(timeline, document))
    except Exception:
        logger.exception("contest_replay contest_id=%s failed", candidate.contest_id)
        report.failed.append(candidate.contest_id)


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


def _discover(store: ObjectStore, listed: list[Entry], report: Report) -> tuple[list[Entry], list[Found]]:
    """The stored snapshots, and the contests in them whose start is still stored."""
    index = drop_expired(store, listed)
    found, report.unread_samples = discover(store, index)
    if len(index) == len(listed):
        return index, found
    whole = [item for item in found if not began_before(index, item)]
    report.start_expired = len(found) - len(whole)
    return index, whole


def publish_replays(
    store: ReplayStore,
    record_of: Callable[[str], ContestRecord],
    now: datetime.datetime,
    *,
    dry_run: bool = False,
    limit: int | None = MAX_CONTESTS_PER_RUN,
    max_attempts: int | None = MAX_ATTEMPTS_PER_RUN,
    min_steps: int = MIN_STEPS,
) -> Report:
    """Build, and unless ``dry_run`` upload, up to ``limit`` missing replays from at most ``max_attempts`` tries.

    A contest with fewer than ``min_steps`` snapshots gets no replay and counts against neither limit.

    ``record_of`` gives what the contest database says about a contest. A failed manifest
    or ``results/recent.json`` read raises: the run cannot tell what is complete.
    """
    report = Report()
    index, found = _discover(store, read_index(store, (now - WINDOW - LEAD).date(), now.date()), report)
    candidates = _candidates(found, index, _recent_contests(store), record_of, now, report)
    pending = _pending(store, candidates, report)
    tried = 0
    while pending and (limit is None or len(report.built) < limit) and (max_attempts is None or tried < max_attempts):
        size = min(
            BATCH,
            BATCH if limit is None else limit - len(report.built),
            BATCH if max_attempts is None else max_attempts - tried,
        )
        batch, pending = pending[:size], pending[size:]
        timelines = _timelines(store, batch)
        short_before = report.too_short
        for candidate in batch:
            _publish_one(store, candidate, timelines.get(candidate.contest_id), now, dry_run, min_steps, report)
        tried += len(batch) - (report.too_short - short_before)
    return report
