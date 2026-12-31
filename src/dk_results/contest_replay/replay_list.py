"""``results/replays.json``: the contests that have a replay file, newest first, with how each VIP did.

Both replay jobs keep it through :func:`update_list`, which holds the merge rules:

- An item from a finished file replaces any other; one from a live file never replaces a finished one.
- An item goes a day before its replay file can: the bucket deletes finished files 365 days and live files 30
  days after upload, and ``expires_at`` counts from a time no later than that upload.
- One writer at a time, so neither job loses the other's change. Nothing is written when nothing changes.
- A new item is saved beside the lock (:func:`queue_item`) until an update takes it, so a failed one is repaired
  by the next run of either job.
- A missing or damaged list is built again from the stored replay files.
"""

from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import logging
import os
from collections.abc import Generator, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dk_results.contest_replay.models import ListedReplay, ReplayList
from dk_results.contest_replay.store import LIVE_REPLAY_PREFIX, REPLAY_PREFIX, ReplayStore
from dk_results.contest_replay.timeline import parse_time
from dk_results.services.json_stable import to_compact_json

logger = logging.getLogger(__name__)

LIST_KEY = "results/replays.json"
# In DFS_STATE_DIR, which both jobs share, as is the file of items still to be listed.
LOCK_NAME = "replay_list.lock"
PENDING_NAME = "replay_list_pending.json"
# What a stored file that is not a usable replay raises from list_item.
UNUSABLE = (ValueError, TypeError, KeyError, IndexError)
# A day short of the bucket's rules, so a daily run drops an item before its file is deleted.
FINISHED_LIFETIME = datetime.timedelta(days=364)
LIVE_LIFETIME = datetime.timedelta(days=29)

Item = dict[str, Any]


def final_margins(document: Mapping[str, Any]) -> list[float | None]:
    """Each VIP's points minus the cash line at the last step, in the file's order; ``None`` when unknown.

    A file that is not a usable replay raises one of :data:`UNUSABLE`.
    """
    cash = document["steps"][-1]["cash_points"]
    margins = []
    for vip in document["vips"]:
        points = vip["points"][-1]
        # A cash line of 0 is one that has no points yet.
        margins.append(round(points - cash, 2) if cash and points is not None else None)
    return margins


def list_item(document: Mapping[str, Any]) -> Item:
    """The list's item for a replay file, finished or live; raises :data:`UNUSABLE` for a file that gives none."""
    last = document["steps"][-1]
    vips = []
    for vip, margin in zip(document["vips"], final_margins(document), strict=True):
        vips.append({"entry_key": vip["entry_key"], "name": vip["name"], "margin": margin, "rank": vip["rank"][-1]})
    live = document.get("live", False)
    expires = parse_time(document["completed_at"] or last["at"]) + (LIVE_LIFETIME if live else FINISHED_LIFETIME)
    names = ("contest_id", "sport", "contest_name", "start_time", "completed_at", "ends_final", "paid_places")
    item = {name: document[name] for name in (*names, "entry_count")}
    item["expires_at"] = expires.astimezone(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    item["vips"] = vips
    if live:
        item["live"] = True
    _check(item)
    return item


def _check(item: Item) -> None:
    ListedReplay.model_validate(item)
    for name in ("start_time", "completed_at", "expires_at"):
        if item[name] is not None:
            parse_time(item[name])


def _document(items: Iterable[Item], now: datetime.datetime) -> dict[str, Any]:
    """The list of ``items`` that have not expired, newest first."""
    kept = [item for item in items if parse_time(item["expires_at"]) > now]
    kept.sort(
        key=lambda item: (parse_time(item["completed_at"] or item["start_time"]), item["contest_id"]), reverse=True
    )
    document = {"schema_version": 1, "replays": kept}
    ReplayList.model_validate(document)
    return document


def _merge(listed: dict[str, Item], items: Iterable[Item]) -> None:
    for item in items:
        current = listed.get(item["contest_id"])
        if current is None or current.get("live") or not item.get("live"):
            listed[item["contest_id"]] = item


@dataclass
class Stored:
    """The items the stored replay files give, and the keys of the files that could not be used."""

    items: list[Item] = field(default_factory=list)
    bad: list[str] = field(default_factory=list)


def _stored_item(store: ReplayStore, key: str, stored: Stored) -> None:
    try:
        document = store.get_json(key)
        if document is None:
            return
        # A live file is listed only once it says the contest is over.
        if not document.get("live") or document["ends_final"]:
            stored.items.append(list_item(document))
    except UNUSABLE:
        logger.warning("replay_list %s is not a usable replay, leaving it out", key, exc_info=True)
        stored.bad.append(key)


def stored_items(store: ReplayStore) -> Stored:
    """Every item the stored replay files give. A failed list or read raises: the result would lack a contest."""
    finished = store.list_keys(REPLAY_PREFIX)
    live = store.list_keys(LIVE_REPLAY_PREFIX)
    done = {key.rsplit("/", 1)[-1] for key in finished}
    stored = Stored()
    for key in [*finished, *(key for key in live if key.rsplit("/", 1)[-1] not in done)]:
        _stored_item(store, key, stored)
    return stored


def _read(store: ReplayStore) -> dict[str, Any] | None:
    """The published list; None when it is absent or damaged. A failed read raises."""
    try:
        document = store.get_json(LIST_KEY)
        if document is not None:
            ReplayList.model_validate(document)
            for item in document["replays"]:
                _check(item)
    except (ValueError, TypeError):
        logger.warning("replay_list %s is damaged", LIST_KEY, exc_info=True)
        return None
    return document


@contextlib.contextmanager
def _locked(lock: Path) -> Generator[None]:
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def _pending(lock: Path) -> dict[str, Item]:
    """The items still to be listed, by contest id. A damaged file is left out; the finished job offers its
    items again, and ``--rebuild-list`` the rest.
    """
    try:
        items = json.loads((lock.parent / PENDING_NAME).read_text(encoding="utf-8"))
        for item in items.values():
            _check(item)
    except FileNotFoundError:
        return {}
    except (AttributeError, *UNUSABLE):
        logger.warning("replay_list %s is damaged, leaving it out", PENDING_NAME, exc_info=True)
        return {}
    return items


def _save_pending(lock: Path, items: Mapping[str, Item]) -> None:
    temporary = lock.parent / f"{PENDING_NAME}.tmp"
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(to_compact_json(items))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, lock.parent / PENDING_NAME)


def has_pending(lock: Path) -> bool:
    """Whether an earlier update has still to take some items. Reads nothing from the store."""
    return (lock.parent / PENDING_NAME).exists()


def queue_item(lock: Path, item: Item) -> None:
    """Save ``item`` for the next update of the list to take."""
    with _locked(lock):
        pending = _pending(lock)
        _merge(pending, [item])
        _save_pending(lock, pending)


def update_list(store: ReplayStore, lock: Path, now: datetime.datetime, items: Iterable[Item] = ()) -> list[str]:
    """Merge ``items`` and the queued ones into the published list and drop the expired ones.

    A failed read or write raises, having changed nothing and kept the queue. Returns the keys of the replay
    files a rebuild had to leave out.
    """
    with _locked(lock):
        published = _read(store)
        listed: dict[str, Item] = {}
        bad: list[str] = []
        if published is None:
            logger.info("replay_list %s is missing or damaged, building it from the replay files", LIST_KEY)
            stored = stored_items(store)
            bad = stored.bad
            _merge(listed, stored.items)
        else:
            _merge(listed, published["replays"])
        _merge(listed, [*_pending(lock).values(), *items])
        document = _document(listed.values(), now)
        if document != published:
            store.put_compact_json(LIST_KEY, document)
        (lock.parent / PENDING_NAME).unlink(missing_ok=True)
    return bad


def rebuild_list(store: ReplayStore, lock: Path | None, now: datetime.datetime) -> tuple[int, Stored]:
    """Replace the list with what the stored replay files give; (items listed, what was read).

    Without a ``lock`` it is a dry run, which writes nothing.
    """
    with contextlib.nullcontext() if lock is None else _locked(lock):
        stored = stored_items(store)
        document = _document(stored.items, now)
        if lock is not None:
            store.put_compact_json(LIST_KEY, document)
    return len(document["replays"]), stored
