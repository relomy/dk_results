"""Each sport's entry in the snapshot's `upcoming_contests`, read from the contest DB alone.

A sport has at most one. A contest that has just started and whose live data is not yet published
holds the entry; otherwise it is the contest the "starting soon" alert picks.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Mapping
from typing import Any

from dk_results import clock
from dk_results.domain.contest import contest_url
from dk_results.domain.sport import Sport
from dk_results.notifications.vip_scan import as_announced, pick_upcoming_contest
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.persistence.notification_store import NotificationStore, VipScan
from dk_results.services.snapshot_v3.normalize import contest_key, to_utc_iso

logger = logging.getLogger(__name__)

# How long after its start a contest without live data is still waiting for it. Past this, unavailable
# standings are an outage or a postponement, and "waiting for first scores" would be wrong.
WAITING_WINDOW = datetime.timedelta(hours=3)


def started_within(
    rows: Mapping[str, ContestRow], window: datetime.timedelta, now: datetime.datetime
) -> dict[str, ContestRow]:
    """The contests of ``rows`` (by sport) that started within ``window`` before ``now``."""
    local = clock.wall(now)
    recent = {}
    for sport_name, row in rows.items():
        start = _start(row.start_date)
        if start is not None and local - start <= window:
            recent[sport_name] = row
    return recent


def upcoming_contests(
    contest_db: ContestDatabase,
    choices: Mapping[str, type[Sport]],
    sport_names: list[str],
    waiting: Mapping[str, ContestRow],
    now: datetime.datetime,
) -> dict[str, dict[str, Any]]:
    """The `upcoming_contests` section, keyed by lowercase sport name; a sport with no contest is left out.

    ``waiting`` holds the just-started contests without live data. A sport that cannot be read is
    logged and left out, so it never stops the feed.
    """
    entries: dict[str, dict[str, Any]] = {}
    for sport_name in sorted(sport_names):
        try:
            store = NotificationStore(contest_db.conn)
            sport = choices[sport_name]
            row = waiting.get(sport_name)
            if row is not None:
                dk_id, name, start_date = row.dk_id, row.name, row.start_date
            elif (pick := pick_upcoming_contest(contest_db, store, sport, now)) is not None:
                dk_id, name, _draft_group, _positions_paid, start_date = pick
            else:
                continue
            start_time = to_utc_iso(str(start_date))
            if start_time is None:
                logger.warning(
                    "upcoming_contest sport=%s dk_id=%s has an unreadable start; leaving it out", sport_name, dk_id
                )
                continue
            entries[sport_name.lower()] = {
                "contest_id": str(dk_id),
                "contest_key": contest_key(sport.name.lower(), dk_id),
                "name": str(name),
                "draftkings_sport": sport.get_draftkings_sport(),
                "start_time": start_time,
                "draftkings_url": contest_url(dk_id),
                **_vip_fields(store.get_vip_scan(int(dk_id)), _start(start_date), now),
            }
        except Exception:
            logger.exception("upcoming_contest sport=%s failed; leaving it out", sport_name)
    return entries


def _start(start_date: object) -> datetime.datetime | None:
    """A stored start (naive system-local), ``None`` when it cannot be read."""
    try:
        return datetime.datetime.fromisoformat(str(start_date))
    except ValueError:
        return None


def _vip_fields(scan: VipScan | None, start: datetime.datetime | None, now: datetime.datetime) -> dict[str, Any]:
    # Entries are locked at the start, so a read does not age past it.
    local = clock.wall(now)
    scan = as_announced(scan, local if start is None else min(local, start))
    if scan is None or scan.scanned_at is None:
        return {"vips": [], "vips_complete": False}
    return {
        "vips": list(scan.names),
        "vips_complete": scan.complete,
        "vips_checked_at": to_utc_iso(scan.scanned_at.astimezone()),
    }
