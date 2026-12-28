"""Stored snapshots for the live replay job, and when to give one up."""

from __future__ import annotations

import datetime
import logging
from typing import Any

from dk_results.contest_replay.discovery import Entry, read_index, read_snapshot
from dk_results.contest_replay.publish import ReplayStore

logger = logging.getLogger(__name__)

# Runs that try a snapshot before it is passed over: about 15 minutes of them. It holds back all newer ones.
LIVE_MAX_FAILURES = 3


class SnapshotReader:
    """One run's reads. ``failures`` counts the runs that could not use a snapshot, by path, and is updated;
    ``failed`` gets each such path once. ``count`` is the snapshots read.

    The count is the snapshot's, not a contest's: a run adds one however many contests fail on it, and once it
    reaches the limit every contest that fails on it passes it over. It is kept until the snapshot can be used.
    """

    def __init__(self, store: ReplayStore, failures: dict[str, int], failed: list[str]) -> None:
        self.store = store
        self.failures = failures
        self.failed = failed
        self.count = 0
        self.cached: tuple[str, dict[str, Any]] | None = None
        self.unread: set[str] = set()
        self.counted: set[str] = set()
        self.listed: tuple[datetime.date, list[Entry]] | None = None

    def entries(self, first_day: datetime.date, last_day: datetime.date) -> list[Entry]:
        """The snapshots listed from ``first_day`` or earlier; the manifests are read once, and again only for
        an earlier day. A failed read raises.
        """
        if self.listed is None or first_day < self.listed[0]:
            self.listed = first_day, read_index(self.store, first_day, last_day)
        return self.listed[1]

    def fetch(self, entry: Entry) -> dict[str, Any] | None:
        if self.cached is not None and self.cached[0] == entry.path:
            return self.cached[1]
        if entry.path in self.unread:
            return None
        self.count += 1
        snapshot = read_snapshot(self.store, entry.path, job="live_replay")
        if snapshot is None:
            self.unread.add(entry.path)
        else:
            self.cached = entry.path, snapshot
        return snapshot

    def gave_up(self, entry: Entry) -> bool:
        """Note that ``entry`` could not be used; True when it is to be passed over."""
        if entry.path not in self.counted:
            self.counted.add(entry.path)
            self.failed.append(entry.path)
            self.failures[entry.path] = self.failures.get(entry.path, 0) + 1
            if self.failures[entry.path] == LIVE_MAX_FAILURES:
                logger.warning("live_replay passing over %s after %d runs", entry.path, LIVE_MAX_FAILURES)
        return self.failures[entry.path] >= LIVE_MAX_FAILURES

    def used(self, entry: Entry) -> None:
        if entry.path not in self.counted:
            self.failures.pop(entry.path, None)
