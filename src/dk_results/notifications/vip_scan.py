"""Which of a sport's contests to follow before lock, and who is in it.

`VipScanner` reads today's entrant lists, saves the VIP names and marks the contest to follow once
it locks; `pick_upcoming_contest` chooses the contest from what was saved, so a reader never calls
DraftKings.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
import time
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol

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
# The warnings wait for the scan, so one run reads for only this long, and gives up early when
# DraftKings keeps failing.
SCAN_BUDGET_SECONDS = 180
MAX_CONSECUTIVE_FAILURES = 3
# A complete read older than this may have missed late entries. A healthy schedule rereads hourly.
STALE_AFTER = datetime.timedelta(minutes=75)


class SavedScans(Protocol):
    """Where the saved VIP scans are read from."""

    def get_vip_scan(self, dk_id: int) -> VipScan | None: ...


def as_announced(scan: VipScan | None, now: datetime.datetime) -> VipScan | None:
    """``scan`` as an alert should word it at ``now`` (naive local): a stale read is no longer complete."""
    if scan and scan.complete and scan.scanned_at and now - scan.scanned_at > STALE_AFTER:
        return dataclasses.replace(scan, complete=False)
    return scan


def _has_saved_vips(scan: VipScan | None) -> bool:
    """What makes a contest the one to follow: the pick, the mark and the scan's stopping point share it."""
    return bool(scan and scan.names)


def pick_upcoming_contest(
    contest_db: ContestDatabase, store: SavedScans, sport_cls: type[Sport], now: datetime.datetime
) -> tuple | None:
    """The sport's upcoming contest to announce, as (dk_id, name, draft_group, positions_paid, start_date).

    Of today's (Eastern) contests, the first in selection order with a saved VIP, else the first. With
    none left today, the next one meeting the sport's criteria, else the next listed. ``None``
    also when today's contests could not be read, so a later day's never stands in for them.
    """
    fee, keyword = sport_cls.sheet_min_entry_fee, sport_cls.keyword
    today = contest_db.get_todays_upcoming_contests(sport_cls.name, fee, keyword, now=now)
    if today is None:
        return None
    for row in today:
        if _has_saved_vips(store.get_vip_scan(row[0])):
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
    pages = max(read.pages, previous.pages if previous else 0)
    if read.names:
        names = tuple(name for name in vip_names if name in read.names or name in saved)
        return VipScan(names, False, pages, now, now)
    if previous is None:
        return VipScan((), False, pages, None, now)
    return VipScan(saved, previous.complete, pages, previous.scanned_at, now)


class VipScanner:
    """Keeps the saved VIP names of the contests locking today, and the followed mark, up to date.

    Each sport's contests are wanted in selection order up to the first with a saved VIP. Of those
    due, the least recently read goes first, so a run cut short leaves the rest at the front of the
    next one.
    """

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        results: ContestResultsPort,
        sport_choices: Mapping[str, type[Sport]],
        vips: list[str],
        now: datetime.datetime,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._db = contest_db
        self._results = results
        self._sport_choices = sport_choices
        self._vips = vips
        self._now = now
        self._monotonic = monotonic

    def run(self, store: NotificationStore) -> None:
        """Read what is due, then mark each sport's pick.

        A failure is logged and left for the next run: the alerts must still go out.
        """
        if self._vips:
            try:
                self._read_due(store)
            except Exception:
                logger.exception("vip scan failed")
        for sport_cls in self._sport_choices.values():
            try:
                self._follow_pick(store, sport_cls)
            except Exception:
                logger.exception("vip follow failed for %s", sport_cls.name)

    def _follow_pick(self, store: NotificationStore, sport_cls: type[Sport]) -> None:
        """Mark the contest the alerts and `!upcoming` pick, if it has a saved VIP.

        Judged at the run's start, as the alerts are. With no pick (none listed, or today's could
        not be read) the marks are left alone.
        """
        row = pick_upcoming_contest(self._db, store, sport_cls, self._now)
        if not row:
            return
        followed = row[0] if _has_saved_vips(store.get_vip_scan(row[0])) else None
        self._db.follow_upcoming_contest(sport_cls.name, followed, now=self._now)

    def _read_due(self, store: NotificationStore) -> None:
        deadline = self._monotonic() + SCAN_BUDGET_SECONDS

        def out_of_time() -> bool:
            return self._monotonic() >= deadline

        now = clock.wall(self._now)
        today = self._todays_contests()
        done: set[int] = set()
        failures = 0
        while due := self._next_due(store, today, done, now):
            if out_of_time() or failures >= MAX_CONSECUTIVE_FAILURES:
                logger.warning("vip_scan stopped early read=%d failures=%d", len(done), failures)
                return
            sport_name, dk_id = due
            try:
                read = read_vip_entrants(self._results, dk_id, self._vips, out_of_time)
                # A read that ran out of time behind others is left unrecorded, to go first next run.
                if read.names or not read.stopped or not done:
                    self._save(store, sport_name, dk_id, read, now)
                failures = failures + 1 if read.failed else 0
            except Exception:
                logger.exception("vip scan failed for %s dk_id=%s", sport_name, dk_id)
            done.add(dk_id)

    def _todays_contests(self) -> dict[str, list[tuple[int, datetime.datetime]]]:
        """Each sport's contests locking today, as (dk_id, start) in selection order."""
        today = {}
        for sport_cls in self._sport_choices.values():
            try:
                rows = self._db.get_todays_upcoming_contests(
                    sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=self._now
                )
                if rows is not None:
                    today[sport_cls.name] = [(row[0], datetime.datetime.fromisoformat(str(row[-1]))) for row in rows]
            except Exception:
                logger.exception("vip scan failed for %s", sport_cls.name)
        return today

    def _next_due(
        self,
        store: NotificationStore,
        today: dict[str, list[tuple[int, datetime.datetime]]],
        done: set[int],
        now: datetime.datetime,
    ) -> tuple[str, int] | None:
        """The (sport, dk_id) to read next, or ``None`` when nothing wanted is due."""
        due: list[tuple[datetime.datetime, str, int]] = []
        for sport_name, contests in today.items():
            for dk_id, start in contests:
                scan = store.get_vip_scan(dk_id)
                if dk_id not in done and _is_due(scan, start, now):
                    due.append((scan.attempted_at if scan else datetime.datetime.min, sport_name, dk_id))
                if _has_saved_vips(scan):
                    break
        if not due:
            return None
        # min() keeps the first of equals: sports as configured, contests in selection order.
        _, sport_name, dk_id = min(due, key=lambda item: item[0])
        return sport_name, dk_id

    def _save(
        self, store: NotificationStore, sport_name: str, dk_id: int, read: EntrantRead, now: datetime.datetime
    ) -> None:
        store.save_vip_scan(dk_id, _merge(store.get_vip_scan(dk_id), read, self._vips, now))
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
