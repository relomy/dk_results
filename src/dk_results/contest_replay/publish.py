"""Publish ``results/replay/<contest_id>.json`` for each completed contest that has none.

No state is kept: a contest is done when its file exists. A contest is built only from snapshots that were all
read, so a failed read publishes nothing and the next run tries again.

Each run also offers the list of replays (:mod:`.replay_list`) an item for every file it published or found. A
published file's item is queued at once, so it is listed even if this run's update fails.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dk_results.contest_replay.assemble import build_replay
from dk_results.contest_replay.discovery import Contest, discover, read_snapshot
from dk_results.contest_replay.replay_list import UNUSABLE, Item, list_item, queue_item, update_list
from dk_results.contest_replay.store import ReplayStore, replay_key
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
SETTLE_UNLISTED = datetime.timedelta(hours=48)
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
    list_failed: bool = False


@dataclass(frozen=True)
class _Candidate:
    contest: Contest
    entry_count: int | None

    @property
    def contest_id(self) -> str:
        return self.contest.contest_id


def _recent_contests(store: ObjectStore) -> dict[str, dict[str, Any]]:
    body = store.get_json(RECENT_KEY) or {}
    return {str(contest["contest_id"]): contest for contest in body.get("contests", [])}


def _settle(contest: Contest, listed: bool) -> datetime.timedelta:
    """How long after it ends a contest waits."""
    if contest.completed_at is None:
        return UNSEEN
    return SETTLE if listed else SETTLE_UNLISTED


def _candidates(
    contests: list[Contest],
    recent: dict[str, dict[str, Any]],
    record_of: Callable[[str], ContestRecord],
    now: datetime.datetime,
    report: Report,
) -> list[_Candidate]:
    """The contests in the window that are over, newest first; counts the ones still waiting."""
    ready: list[tuple[datetime.datetime, str, _Candidate]] = []
    for contest in contests:
        ended = parse_time(contest.completed_at or contest.last_seen)
        if contest.cancelled or record_of(contest.contest_id).cancelled or ended <= now - WINDOW:
            continue
        listed = recent.get(contest.contest_id)
        report.found += 1
        if ended > now - _settle(contest, listed is not None):
            report.waiting += 1
        else:
            ready.append((ended, contest.contest_id, _Candidate(contest, (listed or {}).get("entry_count"))))
    return [candidate for _, _, candidate in sorted(ready, key=lambda r: r[:2], reverse=True)]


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
        for entry in candidate.contest.entries:
            wanted.setdefault((entry.at, entry.path), []).append(candidate.contest_id)
    return [(path, contest_ids) for (_, path), contest_ids in sorted(wanted.items())]


def _timelines(store: ObjectStore, batch: list[_Candidate]) -> dict[str, Timeline]:
    """Each contest's timeline, reading each snapshot once; a contest with an unreadable snapshot is left out."""
    timelines = {candidate.contest_id: Timeline(candidate.contest_id) for candidate in batch}
    for path, contest_ids in _wanted(batch):
        live = [i for i in contest_ids if i in timelines and not timelines[i].complete]
        if live:
            snapshot = read_snapshot(store, path)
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
    completed_at = candidate.contest.completed_at
    if timeline.complete or completed_at is None:
        return False
    return now < parse_time(completed_at) + COMPLETION_WINDOW


def _queue(lock: Path | None, document: dict[str, Any], report: Report) -> None:
    """Queue a published file's item. A failure is only noted: the replay itself is up."""
    if lock is None:
        return
    try:
        queue_item(lock, list_item(document))
    except Exception:
        logger.exception("contest_replay contest_id=%s could not queue its list item", document["contest_id"])
        report.list_failed = True


def _publish_one(
    store: ReplayStore,
    candidate: _Candidate,
    timeline: Timeline | None,
    now: datetime.datetime,
    dry_run: bool,
    min_steps: int,
    report: Report,
    lock: Path | None,
) -> None:
    """Build and publish one replay, noting in ``report`` what became of the contest."""
    try:
        if timeline is None:
            report.failed.append(candidate.contest_id)
        elif _may_still_end_final(candidate, timeline, now):
            report.waiting += 1
        elif len(timeline.steps) < max(min_steps, 1):
            logger.info("contest_replay contest_id=%s too_short steps=%d", candidate.contest_id, len(timeline.steps))
            report.too_short += 1
        else:
            document = build_replay(
                timeline, completed_at=candidate.contest.completed_at, entry_count=candidate.entry_count
            )
            if not dry_run:
                store.put_compact_json(replay_key(candidate.contest_id), document)
                _queue(lock, document, report)
            report.built.append(_built(timeline, document))
    except Exception:
        logger.exception("contest_replay contest_id=%s failed", candidate.contest_id)
        report.failed.append(candidate.contest_id)


def _found_item(contest_id: str, document: dict[str, Any], items: list[Item], report: Report) -> None:
    """Note the list's item for a file already published."""
    try:
        items.append(list_item(document))
    except UNUSABLE:
        logger.warning("contest_replay contest_id=%s published file cannot be listed", contest_id, exc_info=True)
        report.list_failed = True


def _pending(store: ObjectStore, candidates: list[_Candidate], report: Report, items: list[Item]) -> list[_Candidate]:
    """The candidates with no file yet; one whose file cannot be looked up is reported as failed."""
    pending = []
    for candidate in candidates:
        try:
            document = store.get_json(replay_key(candidate.contest_id))
        except Exception:
            logger.warning("contest_replay contest_id=%s lookup failed", candidate.contest_id, exc_info=True)
            report.failed.append(candidate.contest_id)
            continue
        if document is not None:
            report.already_published += 1
            _found_item(candidate.contest_id, document, items, report)
        else:
            pending.append(candidate)
    return pending


def _update_list(
    store: ReplayStore,
    lock: Path | None,
    dry_run: bool,
    items: list[Item],
    now: datetime.datetime,
    report: Report,
) -> None:
    """Offer ``items`` to the list of replays, noting a failure in ``report``. A dry run or no ``lock`` does nothing."""
    if dry_run or lock is None:
        return
    try:
        if update_list(store, lock, now, items):
            report.list_failed = True
    except Exception:
        logger.exception("contest_replay could not update the list of replays; the next run tries again")
        report.list_failed = True


def publish_replays(
    store: ReplayStore,
    record_of: Callable[[str], ContestRecord],
    now: datetime.datetime,
    *,
    list_lock: Path | None,
    dry_run: bool = False,
    limit: int | None = MAX_CONTESTS_PER_RUN,
    max_attempts: int | None = MAX_ATTEMPTS_PER_RUN,
    min_steps: int = MIN_STEPS,
) -> Report:
    """Build, and unless ``dry_run`` upload, up to ``limit`` missing replays from at most ``max_attempts`` tries.

    A contest with fewer than ``min_steps`` snapshots gets no replay and counts against neither limit.

    ``record_of`` gives what the contest database says about a contest. A failed manifest
    or ``results/recent.json`` read raises: the run cannot tell what is complete. A failed
    update of the list of replays is only reported, in ``list_failed``. ``list_lock`` is the
    file both replay jobs lock to update that list; a dry run has none.
    """
    report = Report()
    recent = _recent_contests(store)

    def completed_at_of(contest_id: str) -> str | None:
        return recent.get(contest_id, {}).get("completed_at") or record_of(contest_id).completed_at

    found = discover(store, (now - WINDOW - LEAD).date(), now.date(), completed_at_of)
    report.unread_samples, report.start_expired = found.unread, found.start_expired
    candidates = _candidates(found.contests, recent, record_of, now, report)
    items: list[Item] = []
    pending = _pending(store, candidates, report, items)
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
            timeline = timelines.get(candidate.contest_id)
            _publish_one(store, candidate, timeline, now, dry_run, min_steps, report, list_lock)
        tried += len(batch) - (report.too_short - short_before)
    _update_list(store, list_lock, dry_run, items, now, report)
    return report
