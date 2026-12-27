"""Find the contests the stored snapshots hold, without reading every snapshot.

The day manifests list every snapshot but not its contests, so a sample is read: every ``PROBE_STRIDE``-th
one (two hours of a 5-minute feed) and the first and last of each sport's unbroken stretch. A contest the
feed followed for two hours is in that sample. Its snapshots lie between the samples either side of the
ones that show it.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from dk_results.contest_replay.timeline import GAP, parse_time
from dk_results.feed.object_store import ObjectStore

logger = logging.getLogger(__name__)

PROBE_STRIDE = 24


@dataclass(frozen=True)
class Entry:
    """One stored snapshot, as its day manifest lists it."""

    at: str
    path: str
    sports: frozenset[str]


@dataclass
class Sighting:
    """What the sampled snapshots say about one contest."""

    contest_id: str
    sport: str
    probes: list[int] = field(default_factory=list)
    completed_at: str | None = None
    cancelled: bool = False


@dataclass(frozen=True)
class Found:
    sighting: Sighting
    last_seen: str
    window: tuple[Entry, ...]


def read_index(store: ObjectStore, start: datetime.date, end: datetime.date) -> list[Entry]:
    """Every snapshot the manifests of ``start``..``end`` list, oldest first. A failed read raises."""
    entries: dict[str, Entry] = {}
    for offset in range((end - start).days + 1):
        manifest = store.get_json(f"manifest/{start + datetime.timedelta(days=offset)}.json")
        for item in (manifest or {}).get("snapshots", []):
            entries[item["path"]] = Entry(item["snapshot_at"], item["path"], frozenset(item["sports_present"]))
    return sorted(entries.values(), key=lambda entry: (entry.at, entry.path))


def probe_indices(index: Sequence[Entry]) -> list[int]:
    chosen = set(range(0, len(index), PROBE_STRIDE))
    for sport in {sport for entry in index for sport in entry.sports}:
        previous: int | None = None
        for position, entry in enumerate(index):
            if sport not in entry.sports:
                continue
            if previous is None or parse_time(entry.at) - parse_time(index[previous].at) > GAP:
                chosen.add(position)
                if previous is not None:
                    chosen.add(previous)
            previous = position
        if previous is not None:
            chosen.add(previous)
    return sorted(chosen)


def _note(sightings: dict[str, Sighting], snapshot: dict[str, Any], position: int) -> None:
    for sport, payload in snapshot["sports"].items():
        for contest in payload.get("contests", []):
            contest_id = contest["contest_id"]
            sighting = sightings.setdefault(contest_id, Sighting(contest_id, sport))
            sighting.probes.append(position)
            sighting.completed_at = contest.get("completed_at", sighting.completed_at)
            sighting.cancelled = sighting.cancelled or contest.get("state") == "cancelled"


def _sample(store: ObjectStore, index: Sequence[Entry]) -> tuple[list[Sighting], list[int]]:
    """(the contests sighted, the positions read). A sample that cannot be read is logged and skipped."""
    sightings: dict[str, Sighting] = {}
    read: list[int] = []
    for position in probe_indices(index):
        try:
            snapshot = store.get_json(index[position].path)
            if snapshot is None:
                raise ValueError("listed in its manifest but absent")
            _note(sightings, snapshot, position)
            read.append(position)
        except Exception:
            logger.warning("contest_replay could not read %s", index[position].path, exc_info=True)
    return list(sightings.values()), read


def discover(store: ObjectStore, index: Sequence[Entry]) -> list[Found]:
    """The contests in the sampled snapshots, each with the snapshots that can show it."""
    sightings, read = _sample(store, index)
    found = []
    for sighting in sightings:
        first, last = sighting.probes[0], sighting.probes[-1]
        low = max((p for p in read if p < first), default=0)
        high = min((p for p in read if p > last), default=len(index) - 1)
        window = tuple(entry for entry in index[low : high + 1] if sighting.sport in entry.sports)
        found.append(Found(sighting, index[last].at, window))
    return found
