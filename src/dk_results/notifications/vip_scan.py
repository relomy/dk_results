"""Which of a sport's contests to follow before lock, and who is in it.

`VipScanner` reads today's entrant lists and saves the VIP names; `pick_upcoming_contest` chooses
the contest from what was saved, so a reader never calls DraftKings.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Mapping
from typing import TYPE_CHECKING

from dk_results import clock
from dk_results.notifications.vip_presence import VIP_PRESENT, EntrantRead, read_vip_entrants
from dk_results.persistence.notification_store import VipScan

if TYPE_CHECKING:
    from dk_results.domain.sport import Sport
    from dk_results.notifications.vip_presence import ContestResultsPort
    from dk_results.persistence.contestdatabase import ContestDatabase
    from dk_results.persistence.notification_store import NotificationStore

logger = logging.getLogger(__name__)

# The completion job runs every 10 minutes, so each interval allows a run that starts a little early.
LAST_HOUR = datetime.timedelta(hours=1)
SCAN_EVERY = datetime.timedelta(minutes=55)
# A field this long with no VIP found is read half as often.
LARGE_FIELD_PAGES = 10
LARGE_SCAN_EVERY = datetime.timedelta(minutes=115)
LARGE_SCAN_EVERY_LAST_HOUR = datetime.timedelta(minutes=19)


def pick_upcoming_contest(
    contest_db: ContestDatabase, store: NotificationStore, sport_cls: type[Sport], now: datetime.datetime
) -> tuple | None:
    """The sport's upcoming contest to announce, as (dk_id, name, draft_group, positions_paid, start_date).

    Of today's (Eastern) contests, the first in selection order with a saved VIP, else the first. With
    none left today, the next one meeting the sport's criteria, else the next listed.
    """
    fee, keyword = sport_cls.sheet_min_entry_fee, sport_cls.keyword
    today = contest_db.get_todays_upcoming_contests(sport_cls.name, fee, keyword, now=now)
    for row in today:
        scan = store.get_vip_scan(row[0])
        if scan and scan.names:
            return row
    if today:
        return today[0]
    match = contest_db.get_next_upcoming_contest(sport_cls.name, fee, keyword, now=now)
    return match or contest_db.get_next_upcoming_contest_any(sport_cls.name, now=now)


def _is_due(scan: VipScan | None, start: datetime.datetime, now: datetime.datetime) -> bool:
    """Whether a contest starting at ``start`` should be read again (all naive local)."""
    if scan is None:
        return True
    large_without_vip = not scan.names and scan.pages > LARGE_FIELD_PAGES
    if start - now <= LAST_HOUR:
        interval = LARGE_SCAN_EVERY_LAST_HOUR if large_without_vip else datetime.timedelta(0)
    else:
        interval = LARGE_SCAN_EVERY if large_without_vip else SCAN_EVERY
    return now - scan.attempted_at >= interval


def _merge(previous: VipScan | None, read: EntrantRead, vip_names: list[str], now: datetime.datetime) -> VipScan:
    """What to save after ``read``. A read cut short adds names but never removes any."""
    saved = previous.names if previous else ()
    if read.complete:
        return VipScan(read.names, True, read.pages, now, now)
    pages = read.pages or (previous.pages if previous else 0)
    if read.names:
        names = tuple(name for name in vip_names if name in read.names or name in saved)
        return VipScan(names, False, pages, now, now)
    if previous is None:
        return VipScan((), False, pages, None, now)
    return VipScan(saved, previous.complete, pages, previous.scanned_at, now)


class VipScanner:
    """Keeps the saved VIP names of the contests locking today up to date."""

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        results: ContestResultsPort,
        sport_choices: Mapping[str, type[Sport]],
        vips: list[str],
        now: datetime.datetime,
    ) -> None:
        self._db = contest_db
        self._results = results
        self._sport_choices = sport_choices
        self._vips = vips
        self._now = now

    def run(self, store: NotificationStore) -> None:
        if not self._vips:
            return
        for sport_cls in self._sport_choices.values():
            try:
                self._scan_sport(store, sport_cls)
            except Exception:
                logger.exception("vip scan failed for %s", sport_cls.name)

    def _scan_sport(self, store: NotificationStore, sport_cls: type[Sport]) -> None:
        """Read today's contests in selection order, stopping at the first with a VIP."""
        now = clock.wall(self._now)
        for dk_id, *_, start_date in self._db.get_todays_upcoming_contests(
            sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=self._now
        ):
            scan = store.get_vip_scan(dk_id)
            if _is_due(scan, datetime.datetime.fromisoformat(str(start_date)), now):
                scan = self._scan(store, sport_cls.name, dk_id, scan, now)
            if scan and scan.names:
                return

    def _scan(
        self,
        store: NotificationStore,
        sport_name: str,
        dk_id: int,
        previous: VipScan | None,
        now: datetime.datetime,
    ) -> VipScan:
        read = read_vip_entrants(self._results, dk_id, self._vips)
        scan = _merge(previous, read, self._vips, now)
        store.save_vip_scan(dk_id, scan)
        if read.names:
            store.upsert_presence(dk_id, VIP_PRESENT, self._now)
        logger.info(
            "vip_scan sport=%s dk_id=%s found=%d complete=%s pages=%d",
            sport_name,
            dk_id,
            len(read.names),
            read.complete,
            read.pages,
        )
        return scan
