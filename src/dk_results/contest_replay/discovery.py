"""Find the contests the stored snapshots hold, and each one's snapshots, without reading them all.

The day manifests list every snapshot but not its contests, so a sample is read: every ``PROBE_STRIDE``-th
one (two hours of a 5-minute feed) and the first and last of each sport's unbroken stretch. A contest the
feed followed for two hours is in that sample. Its snapshots start at its ``start_time``, or at the sample
before the first one that shows it if that is earlier, and end at the sample after the last one.
"""

from __future__ import annotations

import datetime
import logging
from bisect import bisect_left, bisect_right
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from dk_results.contest_replay.timeline import GAP, parse_time
from dk_results.feed.object_store import ObjectStore, ObjectStoreError
from dk_results.persistence.completed_contests import COMPLETION_WINDOW

logger = logging.getLogger(__name__)

PROBE_STRIDE = 24


@dataclass(frozen=True)
class Entry:
    """One stored snapshot, as its day manifest lists it."""

    at: str
    path: str
    sports: frozenset[str]


@dataclass(frozen=True)
class Contest:
    """A contest the sample shows; ``entries`` are the snapshots that may show it, oldest first."""

    contest_id: str
    sport: str
    completed_at: str | None
    cancelled: bool
    last_seen: str
    entries: tuple[Entry, ...]


@dataclass(frozen=True)
class Discovery:
    """``unread`` samples could hide a contest; ``start_expired`` contests are left out, their start deleted."""

    contests: list[Contest]
    unread: int
    start_expired: int


@dataclass
class _Sighting:
    """What the sampled snapshots say about one contest."""

    contest_id: str
    sport: str
    start_time: str
    probes: list[int] = field(default_factory=list)
    completed_at: str | None = None
    cancelled: bool = False


def _at(entry: Entry) -> datetime.datetime:
    return parse_time(entry.at)


def read_snapshot(store: ObjectStore, path: str, *, job: str = "contest_replay") -> dict[str, Any] | None:
    """The snapshot at ``path``; None, with a warning, when it cannot be read or is absent."""
    try:
        snapshot = store.get_json(path)
        if snapshot is None:
            raise ValueError("listed in its manifest but absent")
    except Exception:
        logger.warning("%s could not read %s", job, path, exc_info=True)
        return None
    return snapshot


def read_index(store: ObjectStore, start: datetime.date, end: datetime.date) -> list[Entry]:
    """Every snapshot the manifests of ``start``..``end`` list, oldest first. A failed read raises."""
    entries: dict[str, Entry] = {}
    for offset in range((end - start).days + 1):
        manifest = store.get_json(f"manifest/{start + datetime.timedelta(days=offset)}.json")
        for item in (manifest or {}).get("snapshots", []):
            entries[item["path"]] = Entry(item["snapshot_at"], item["path"], frozenset(item["sports_present"]))
    return sorted(entries.values(), key=lambda entry: (entry.at, entry.path))


def _expired(store: ObjectStore, entry: Entry) -> bool:
    """Whether the snapshot is gone. One that cannot be read counts as stored, so it is reported."""
    try:
        return store.get_json(entry.path) is None
    except ObjectStoreError:
        return False


def _drop_expired(store: ObjectStore, index: list[Entry]) -> list[Entry]:
    """``index`` without the oldest snapshots, which the bucket has deleted but the manifests still list.

    The bucket deletes by age, so the first stored one is found by bisection.
    """
    if not index or not _expired(store, index[0]):
        return index
    return index[bisect_left(range(len(index)), True, key=lambda i: not _expired(store, index[i])) :]


def _probe_indices(index: Sequence[Entry]) -> list[int]:
    chosen = set(range(0, len(index), PROBE_STRIDE))
    for sport in {sport for entry in index for sport in entry.sports}:
        previous: int | None = None
        for position, entry in enumerate(index):
            if sport not in entry.sports:
                continue
            if previous is None or _at(entry) - _at(index[previous]) > GAP:
                chosen.add(position)
                if previous is not None:
                    chosen.add(previous)
            previous = position
        if previous is not None:
            chosen.add(previous)
    return sorted(chosen)


def _note(sightings: dict[str, _Sighting], snapshot: dict[str, Any], position: int) -> None:
    for sport, payload in snapshot["sports"].items():
        for contest in payload.get("contests", []):
            contest_id = contest["contest_id"]
            sighting = sightings.get(contest_id)
            if sighting is None:
                sighting = sightings[contest_id] = _Sighting(contest_id, sport, contest["start_time"])
            sighting.probes.append(position)
            sighting.start_time = contest["start_time"]
            sighting.completed_at = contest.get("completed_at", sighting.completed_at)
            sighting.cancelled = sighting.cancelled or contest.get("state") == "cancelled"


def _sample(store: ObjectStore, index: Sequence[Entry]) -> tuple[list[_Sighting], list[int], int]:
    """(the contests sighted, the positions read, the samples that could not be read)."""
    sightings: dict[str, _Sighting] = {}
    read: list[int] = []
    unread = 0
    for position in _probe_indices(index):
        snapshot = read_snapshot(store, index[position].path)
        if snapshot is None:
            unread += 1
            continue
        try:
            _note(sightings, snapshot, position)
            read.append(position)
        except Exception:
            logger.warning("contest_replay bad snapshot %s", index[position].path, exc_info=True)
            unread += 1
    return list(sightings.values()), read, unread


def _contest(index: Sequence[Entry], read: Sequence[int], sighting: _Sighting, completed_at: str | None) -> Contest:
    """The sighted contest with its snapshots.

    A completed contest can return for its final snapshots after a switch that no sample saw, so with
    ``completed_at`` known they run on until the completion window closes.
    """
    first, last = sighting.probes[0], sighting.probes[-1]
    previous_sample = max((p for p in read if p < first), default=0)
    low = min(previous_sample, bisect_left(index, parse_time(sighting.start_time), key=_at))
    high = min((p for p in read if p > last), default=len(index) - 1)
    if completed_at is not None:
        high = max(high, bisect_right(index, parse_time(completed_at) + COMPLETION_WINDOW, key=_at) - 1)
    return Contest(
        contest_id=sighting.contest_id,
        sport=sighting.sport,
        completed_at=completed_at,
        cancelled=sighting.cancelled,
        last_seen=index[last].at,
        entries=tuple(entry for entry in index[low : high + 1] if sighting.sport in entry.sports),
    )


def discover(
    store: ObjectStore,
    first_day: datetime.date,
    last_day: datetime.date,
    completed_at_of: Callable[[str], str | None],
) -> Discovery:
    """The contests in the snapshots stored for ``first_day``..``last_day``.

    ``completed_at_of`` gives a completion time for a contest whose sampled snapshots carry none. When the
    bucket has deleted snapshots, a contest that started before the oldest stored one is left out. A failed
    manifest read raises.
    """
    listed = read_index(store, first_day, last_day)
    index = _drop_expired(store, listed)
    sightings, read, unread = _sample(store, index)
    expired = len(index) < len(listed)
    whole = [s for s in sightings if not (expired and parse_time(s.start_time) < _at(index[0]))]
    contests = [_contest(index, read, s, s.completed_at or completed_at_of(s.contest_id)) for s in whole]
    return Discovery(contests, unread, len(sightings) - len(whole))
