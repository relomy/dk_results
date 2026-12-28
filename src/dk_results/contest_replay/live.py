"""Publish ``results/live-replay/<contest_id>.json`` for the contests the newest snapshots show.

Each run reads the day manifest and the snapshots added since the last run, appends them to each contest's saved
history and uploads the files that changed. A contest whose history is missing or behind is first brought up to
date from the stored snapshots, at most :data:`LIVE_MAX_READS` a run, and published only then. A snapshot that
cannot be read is not counted as handled; after :data:`~.snapshot_reader.LIVE_MAX_FAILURES` runs it is passed over,
so it cannot stop the rest.

A file that says the contest is over also goes into the list of replays (:mod:`.replay_list`), which keeps its
item until an update takes it.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
import re
import shutil
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dk_results.contest_replay.assemble import build_replay
from dk_results.contest_replay.discovery import Entry
from dk_results.contest_replay.live_state import Index, StateDir, Tracked, reduce_snapshot, run_lock
from dk_results.contest_replay.replay_list import (
    LOCK_NAME,
    UNUSABLE,
    has_pending,
    list_item,
    queue_item,
    update_list,
)
from dk_results.contest_replay.snapshot_reader import SnapshotReader
from dk_results.contest_replay.store import ReplayStore, live_replay_key, replay_key
from dk_results.contest_replay.timeline import Timeline, find_contest, parse_time
from dk_results.persistence.completed_contests import COMPLETION_WINDOW

logger = logging.getLogger(__name__)

# Snapshots read in one run, about two hours of a 5-minute feed.
LIVE_MAX_READS = 24
# The first file is published at the second step.
LIVE_MIN_STEPS = 2
# How long after a contest was last seen its state is kept when no finished replay appears.
KEEP = datetime.timedelta(days=14)
# How far back manifests are read.
LOOKBACK = datetime.timedelta(days=30)
# How often the finished replay is looked for: once completed, and once merely gone from the feed.
CHECK_COMPLETED = datetime.timedelta(hours=1)
CHECK_UNSEEN = datetime.timedelta(hours=6)
_CONTEST_ID = re.compile(r"[0-9]{1,20}")
_SECOND = datetime.timedelta(seconds=1)


@dataclass
class LiveReport:
    """``read`` snapshots, the contests ``published``, those still ``backfilling`` and what ``failed``."""

    read: int = 0
    published: list[str] = field(default_factory=list)
    backfilling: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    list_failed: bool = False
    locked: bool = False


def _before(start_time: str) -> str:
    """A time just before ``start_time``, so backfilling after it takes a snapshot made at the start."""
    return (parse_time(start_time) - _SECOND).isoformat()


def _takes_snapshots(tracked: Tracked, contest: Mapping[str, Any]) -> bool:
    """Whether the contest's history still grows; a snapshot showing it cancelled ends that."""
    if tracked.status == "open" and contest.get("state") == "cancelled":
        tracked.status = "cancelled"
        tracked.backfill_after = None
    return tracked.status == "open" and not (tracked.complete and tracked.backfill_after is None)


def _between(entries: list[Entry], sport: str, after: str, until: str) -> list[Entry]:
    """The entries with ``sport`` later than ``after`` and no later than ``until``."""
    low, high = parse_time(after), parse_time(until)
    return [entry for entry in entries if sport in entry.sports and low < parse_time(entry.at) <= high]


class _Run:
    def __init__(
        self, store: ReplayStore, state: StateDir, now: datetime.datetime, list_lock: Path | None = None
    ) -> None:
        # None in a dry run, which leaves the list of replays alone.
        self.list_lock = list_lock
        self.store = store
        self.state = state
        self.now = now
        self.report = LiveReport()
        self.index: Index = state.load_index()
        self.timelines: dict[str, Timeline] = {}
        self.caught_up = True
        self.reader = SnapshotReader(store, self.index.failures, self.report.failed)

    # State.

    def adopt_files(self) -> None:
        """Track the contests that have a history file the index does not know, as after a lost index."""
        for contest_id in self.state.contest_ids():
            if contest_id in self.index.contests:
                continue
            timeline = self.state.load(contest_id)
            if timeline.last_at is None:
                logger.warning("live_replay contest_id=%s nothing readable in its history, deleting it", contest_id)
                self.report.failed.append(contest_id)
                self.state.delete(contest_id)
                continue
            tracked = Tracked(timeline.sport, timeline.start_time, timeline.last_at, backfill_after=timeline.last_at)
            tracked.follow(timeline)
            self.index.contests[contest_id] = tracked
            self.timelines[contest_id] = timeline

    def timeline(self, contest_id: str) -> Timeline:
        """The contest's timeline. Loading it brings the index up to the file, which a run that ended early may
        have left ahead; a file that holds less than the index says is set to be backfilled.
        """
        if contest_id not in self.timelines:
            tracked = self.index.contests[contest_id]
            timeline = self.timelines[contest_id] = self.state.load(contest_id)
            lost = tracked.last_at is not None and (
                timeline.last_at is None or parse_time(timeline.last_at) < parse_time(tracked.last_at)
            )
            if lost:
                tracked.backfill_after = timeline.last_at or _before(tracked.start_time)
                tracked.published = None
            tracked.follow(timeline)
        return self.timelines[contest_id]

    def forget_state(self, contest_id: str) -> None:
        self.state.delete(contest_id)
        self.timelines.pop(contest_id, None)

    def has_finished_replay(self, contest_id: str) -> bool:
        return self.store.get_json(replay_key(contest_id)) is not None

    def track(self, contest_id: str, sport: str, contest: Mapping[str, Any], at: str) -> Tracked:
        tracked = self.index.contests.get(contest_id)
        if tracked is not None:
            return tracked
        start_time = contest["start_time"]
        tracked = Tracked(sport, start_time, at)
        if contest.get("state") == "completed" and self.has_finished_replay(contest_id):
            tracked.status = "finished"
        elif parse_time(start_time) < parse_time(self.index.since or at):
            tracked.backfill_after = _before(start_time)
        self.index.contests[contest_id] = tracked
        return tracked

    # Snapshots.

    def apply(self, contest_id: str, snapshot: Mapping[str, Any], *, backfill: bool) -> None:
        """Append ``snapshot`` to the contest's history, unless it is one for the backfill to add."""
        found = find_contest(snapshot, contest_id)
        if found is None:
            return
        sport, payload, contest = found
        tracked = self.index.contests[contest_id]
        at = snapshot["snapshot_at"]
        if parse_time(at) > parse_time(tracked.last_seen):
            tracked.last_seen = at
        if not _takes_snapshots(tracked, contest):
            return
        if at == tracked.last_seen:
            tracked.start_time = contest["start_time"]
        self.timeline(contest_id)
        if tracked.backfill_after is None or backfill:
            self.append(contest_id, tracked, reduce_snapshot(snapshot, sport, payload, contest))

    def append(self, contest_id: str, tracked: Tracked, line: Mapping[str, Any]) -> None:
        timeline = self.timeline(contest_id)
        try:
            if timeline.add(line):
                self.state.append(contest_id, line)
        except Exception:
            # The timeline may hold half of it, so it is read from the file again.
            del self.timelines[contest_id]
            raise
        tracked.follow(timeline)

    def consume(self, entry: Entry, contest_id: str | None) -> bool:
        """Take ``entry`` into ``contest_id``'s history, or into every current one; False to retry next run."""
        snapshot = self.reader.fetch(entry)
        if snapshot is None:
            return self.reader.gave_up(entry)
        try:
            if contest_id is not None:
                self.apply(contest_id, snapshot, backfill=True)
            else:
                self.take_all(snapshot)
        except Exception:
            logger.warning("live_replay could not use %s", entry.path, exc_info=True)
            return self.reader.gave_up(entry)
        self.reader.used(entry)
        return True

    def take_all(self, snapshot: Mapping[str, Any]) -> None:
        for sport, payload in snapshot["sports"].items():
            for contest in payload.get("contests", []):
                contest_id = contest["contest_id"]
                if not _CONTEST_ID.fullmatch(contest_id):
                    logger.warning("live_replay skipping a contest whose id is not a number: %r", contest_id)
                    continue
                self.take_one(contest_id, sport, contest, snapshot)

    def take_one(self, contest_id: str, sport: str, contest: Mapping[str, Any], snapshot: Mapping[str, Any]) -> None:
        """Take ``snapshot`` for one contest. A failure puts that contest behind, to retry on its own, so it
        holds up no other.
        """
        try:
            self.track(contest_id, sport, contest, snapshot["snapshot_at"])
            self.apply(contest_id, snapshot, backfill=False)
        except Exception:
            logger.warning("live_replay contest_id=%s could not use a snapshot", contest_id, exc_info=True)
            self.report.failed.append(contest_id)
            tracked = self.index.contests.get(contest_id)
            if tracked is not None and tracked.backfill_after is None:
                tracked.backfill_after = tracked.last_at or _before(tracked.start_time)

    def entries(self) -> list[Entry]:
        """The snapshots listed from the oldest day still needed to today."""
        needed = [t.backfill_after for t in self.index.contests.values() if t.backfill_after is not None]
        if self.index.cursor is not None:
            needed.append(self.index.cursor)
        oldest = min((parse_time(value) for value in needed), default=self.now - datetime.timedelta(days=1))
        return self.reader.entries(max(oldest, self.now - LOOKBACK).date(), self.now.date())

    def forward(self) -> None:
        """Handle the snapshots added since the last run; the first run takes the newest alone."""
        entries = self.entries()
        cursor = self.index.cursor
        new = [e for e in entries if cursor is None or parse_time(e.at) > parse_time(cursor)]
        if cursor is None:
            new = new[-1:]
            self.index.since = new[0].at if new else None
        self.caught_up = len(new) <= LIVE_MAX_READS
        for entry in new[:LIVE_MAX_READS]:
            if not self.consume(entry, None):
                self.caught_up = False
                break
            self.index.cursor = entry.at

    def backfill(self) -> None:
        """Bring the contests that are behind up to the cursor, the least far behind first."""
        behind = [(i, t) for i, t in self.index.contests.items() if t.backfill_after and t.status == "open"]
        if not behind:
            return
        entries = self.entries()
        for contest_id, tracked in sorted(behind, key=lambda i: parse_time(i[1].backfill_after or ""), reverse=True):
            self.backfill_one(contest_id, tracked, entries)

    def backfill_one(self, contest_id: str, tracked: Tracked, entries: list[Entry]) -> None:
        cursor = self.index.cursor
        if cursor is None:
            return
        timeline = self.timeline(contest_id)
        for entry in _between(entries, tracked.sport, tracked.backfill_after or "", cursor):
            if timeline.complete or tracked.status != "open":
                break
            if self.reader.count >= LIVE_MAX_READS or not self.consume(entry, contest_id):
                return
            tracked.backfill_after = entry.at
            timeline = self.timeline(contest_id)
        tracked.backfill_after = None

    # Publishing.

    def ends_final(self, tracked: Tracked) -> bool:
        """Whether the file is to say the contest is over: it has a full final step, or no more can come."""
        if tracked.complete:
            return True
        if not tracked.held or tracked.completed_at is None:
            return False
        return self.now >= parse_time(tracked.completed_at) + COMPLETION_WINDOW

    def upload(self, contest_id: str, document: Mapping[str, Any], final: bool) -> None:
        """Upload the live file; one saying the contest is over is due for the list of replays.

        A file the list cannot hold counts as published, as its replay is up; a failure to queue its item raises.
        """
        self.store.put_compact_json(live_replay_key(contest_id), dict(document))
        if not final or self.list_lock is None:
            return
        try:
            item = list_item(document)
        except UNUSABLE:
            logger.warning("live_replay contest_id=%s published file cannot be listed", contest_id, exc_info=True)
            self.report.list_failed = True
            return
        queue_item(self.list_lock, item)

    def publish_one(self, contest_id: str, tracked: Tracked) -> None:
        final = self.ends_final(tracked)
        if tracked.last_at is None or tracked.published == [tracked.last_at, final]:
            return
        timeline = self.timeline(contest_id)
        if tracked.backfill_after is not None:
            return
        if final and not timeline.complete:
            # finish() is for good, so it runs on a copy: the saved history can still gain a full final step.
            timeline = dataclasses.replace(timeline, steps=list(timeline.steps), taken=list(timeline.taken))
            timeline.finish()
        if len(timeline.steps) < LIVE_MIN_STEPS:
            return
        document = build_replay(timeline, completed_at=None, entry_count=timeline.max_entries)
        document["live"] = True
        self.upload(contest_id, document, final)
        tracked.published = [tracked.last_at, final]
        self.report.published.append(contest_id)
        self.state.save_index(self.index)

    def publish(self) -> None:
        if not self.caught_up:
            return
        for contest_id, tracked in sorted(self.index.contests.items()):
            if tracked.status != "open" or tracked.backfill_after is not None:
                continue
            try:
                self.publish_one(contest_id, tracked)
            except Exception:
                logger.exception("live_replay contest_id=%s failed", contest_id)
                self.report.failed.append(contest_id)

    def update_replay_list(self) -> None:
        """Bring the list of replays up to date when items are queued, by this run or an earlier one."""
        if self.list_lock is None or not has_pending(self.list_lock):
            return
        try:
            if update_list(self.store, self.list_lock, self.now):
                self.report.list_failed = True
        except Exception:
            logger.exception("live_replay could not update the list of replays; the next run tries again")
            self.report.list_failed = True

    # Cleanup.

    def clean_one(self, contest_id: str, tracked: Tracked) -> None:
        """Drop the contest's state once its finished replay exists, or long after it was last seen."""
        unseen = self.now - parse_time(tracked.last_seen)
        if unseen > KEEP:
            self.forget_state(contest_id)
            del self.index.contests[contest_id]
            return
        completed = tracked.completed_at is not None
        if tracked.status == "finished" or not (completed or unseen > CHECK_COMPLETED):
            return
        every = CHECK_COMPLETED if completed else CHECK_UNSEEN
        if tracked.checked_at is not None and self.now - parse_time(tracked.checked_at) < every:
            return
        tracked.checked_at = self.now.isoformat()
        if self.has_finished_replay(contest_id):
            tracked.status = "finished"
            tracked.backfill_after = None
            self.forget_state(contest_id)

    def clean(self) -> None:
        for contest_id, tracked in list(self.index.contests.items()):
            try:
                self.clean_one(contest_id, tracked)
            except Exception:
                logger.warning("live_replay contest_id=%s cleanup failed", contest_id, exc_info=True)
                self.report.failed.append(contest_id)

    def run(self) -> LiveReport:
        self.adopt_files()
        self.forward()
        self.backfill()
        self.state.save_index(self.index)
        self.publish()
        self.update_replay_list()
        self.clean()
        self.state.save_index(self.index)
        self.report.read = self.reader.count
        self.report.backfilling = sorted(i for i, t in self.index.contests.items() if t.backfill_after is not None)
        return self.report


class _NoUploads:
    """``store`` for a dry run: reads pass through, uploads go nowhere."""

    def __init__(self, store: ReplayStore) -> None:
        self._store = store

    def get_json(self, key: str) -> dict[str, Any] | None:
        return self._store.get_json(key)

    def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
        pass

    def put_compact_json(self, key: str, body: dict[str, Any]) -> None:
        pass

    def list_keys(self, prefix: str) -> list[str]:
        return self._store.list_keys(prefix)


def publish_live_replays(
    store: ReplayStore, directory: Path, now: datetime.datetime, *, dry_run: bool = False
) -> LiveReport:
    """Run the job once with its state in ``directory``. A failed manifest read raises.

    ``directory`` is a subdirectory of the state directory, which holds the list's lock.

    A dry run works on a throwaway copy of the state and uploads nothing; ``published`` then names the files a
    real run would have uploaded.
    """
    if dry_run:
        with tempfile.TemporaryDirectory() as temporary:
            if directory.is_dir():
                shutil.copytree(directory, temporary, dirs_exist_ok=True)
            return _Run(_NoUploads(store), StateDir(Path(temporary)), now).run()
    with run_lock(directory) as held:
        if not held:
            return LiveReport(locked=True)
        return _Run(store, StateDir(directory), now, directory.parent / LOCK_NAME).run()
