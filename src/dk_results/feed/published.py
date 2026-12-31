"""Whether the last published snapshot holds live data that this run could not refresh.

The object store is the record of what was published, so nothing extra is stored (ADR-0024).
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Callable, Mapping
from typing import Any

from dk_results.feed.object_store import ObjectStore
from dk_results.feed.pipeline import LATEST_KEY
from dk_results.persistence.contestdatabase import ContestDatabase

logger = logging.getLogger(__name__)

# How long a contest that cannot be read keeps the last snapshot in place, so one that is never closed does
# not stop the feed publishing.
HOLD_WINDOW = datetime.timedelta(hours=24)

SnapshotReader = Callable[[], Mapping[str, Any] | None]


def read_last_published(store: ObjectStore) -> dict[str, Any] | None:
    """The snapshot ``latest.json`` names; ``None`` when nothing has been published."""
    latest = store.get_json(LATEST_KEY)
    return None if latest is None else store.get_json(str(latest["latest_snapshot_path"]))


def holds_live_data(read: SnapshotReader, contest_db: ContestDatabase, now: datetime.datetime) -> bool:
    """Whether the last snapshot, under ``HOLD_WINDOW`` old, carries a contest that is still not completed.

    A snapshot that cannot be read counts as holding one, so a fault never replaces live data.
    """
    try:
        snapshot = read()
        if snapshot is None or now - datetime.datetime.fromisoformat(snapshot["snapshot_at"]) > HOLD_WINDOW:
            return False
        rows = [
            contest_db.get_contest_by_id(int(contest["contest_id"]))
            for section in snapshot["sports"].values()
            for contest in section.get("contests", [])
        ]
    except Exception:
        logger.exception("last published snapshot could not be read; keeping it")
        return True
    return any(row is not None and not row.contest_completed for row in rows)
