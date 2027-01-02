"""Contest-state sync: one contest's DraftKings state, written back when it changed.

`fetch_contest_state` reads a contest's detail through `ContestResultsPort` and
normalizes it to ``{"completed", "status", "entries", "positions_paid",
"places_paid", "field_entries"}`` (or ``None`` when the read fails or the contest is not live or finished).
`ContestSync` walks the incomplete contests, compares each with the stored row
and updates it, skips the draft groups that need no further fetch this run, and
announces a contest's live / completed transition.
"""

from __future__ import annotations

import datetime
import logging
from typing import TYPE_CHECKING, Any

from dk_results.persistence.notification_store import PendingContestEnd

if TYPE_CHECKING:
    from dk_results.completion_processor.announcer import MilestoneAnnouncer
    from dk_results.completion_processor.contest_end import ContestEndAnnouncer
    from dk_results.completion_processor.ports import CompletionProcessorConfig
    from dk_results.notifications.vip_presence import ContestResultsPort
    from dk_results.persistence.contestdatabase import ContestDatabase
    from dk_results.persistence.notification_store import NotificationStore

# The package name: log lines keep the `dk_results.completion_processor` logger.
logger = logging.getLogger(__package__)

COMPLETED_STATUSES = ("COMPLETED", "CANCELLED")

# How long after a contest was first seen as ended its announcement is retried.
END_RETRY_WINDOW = datetime.timedelta(hours=2)


def _places_paid(payout_summary: Any) -> int | None:
    """Last paid position across every payout tier (``positions_paid`` is the first tier's only)."""
    positions = [tier.get("maxPosition") for tier in payout_summary if isinstance(tier, dict)]
    return max((position for position in positions if type(position) is int), default=None)


def _normalize_contest_state(response_json: dict) -> dict | None:
    cd = response_json["contestDetail"]
    payout_summary = cd["payoutSummary"]

    positions_paid = payout_summary[0]["maxPosition"]
    status = cd["contestStateDetail"]
    entries = cd["maximumEntries"]

    status = status.upper()

    if status in ["COMPLETED", "LIVE", "CANCELLED"]:
        # set completed status
        completed = 1 if status in COMPLETED_STATUSES else 0
        return {
            "completed": completed,
            "status": status,
            "entries": entries,
            "positions_paid": positions_paid,
            "places_paid": _places_paid(payout_summary),
            # The actual field; "entries" above is the contest's capacity.
            "field_entries": cd.get("entries"),
        }
    return None


def fetch_contest_state(results: ContestResultsPort, dk_id) -> dict | None:
    return _read_contest_state(results, dk_id)[0]


def _read_contest_state(results: ContestResultsPort, dk_id) -> tuple[dict | None, bool]:
    """``fetch_contest_state`` plus whether the read worked: a contest not yet live is read, with no state."""
    decode_error: ValueError | None = None
    missing_key: KeyError | None = None
    try:
        return _normalize_contest_state(results.get_contest_detail(dk_id)), True
    except ValueError as val_err:
        decode_error = val_err
    except KeyError as key_err:
        missing_key = key_err
    except Exception:
        logger.exception("Request error")

    # Logged outside the handlers: these failures are expected, so no traceback.
    if decode_error is not None:
        logger.error("JSON decoding error: %s", decode_error)
    elif missing_key is not None:
        logger.error("Key error: %s", missing_key)

    return None, False


def _worked(*kinds: list[bool]) -> bool:
    """Whether each kind of work (syncs, writes) worked as a whole: one did, or none was tried."""
    return all(any(outcomes) or not outcomes for outcomes in kinds)


class ContestSync:
    """Advances stored contest rows to their DraftKings state and announces live / completed."""

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        results: ContestResultsPort,
        config: CompletionProcessorConfig,
        announcer: MilestoneAnnouncer,
        contest_end: ContestEndAnnouncer,
        now: datetime.datetime,
    ) -> None:
        self._db = contest_db
        self._results = results
        self._config = config
        self._announcer = announcer
        self._contest_end = contest_end
        self._now = now

    def run(self, store: NotificationStore, *, announce: bool) -> bool:
        """Sync every incomplete contest, announcing transitions when ``announce`` (needs a sender).

        A contest whose sync or announcement fails is logged and does not stop the rest. Ended
        announcements left over from earlier runs are retried last, so a slow one delays nothing.

        ``False`` when the incomplete contests could not be listed, every one tried failed to sync, or
        every state write failed. A failed announcement or retry does not count.
        """
        # Read before the sync, so a contest that fails in this run waits for the next one.
        pending = store.get_end_pending() if announce else []
        healthy = self._sync_incomplete_contests(store, announce=announce)
        self._retry_pending_ends(store, pending)
        return healthy

    def _sync_incomplete_contests(self, store: NotificationStore, *, announce: bool) -> bool:
        incomplete_contests = self._db.get_incomplete_contests(now=self._now)

        if not incomplete_contests:
            # None is a read that failed (already logged); an empty list is nothing to do.
            return incomplete_contests is not None

        logger.info("found %i incomplete contests", len(incomplete_contests))

        skip_draft_groups: list[int] = []
        outcomes: list[bool] = []
        writes: list[bool] = []

        for (
            dk_id,
            draft_group,
            entries,
            positions_paid,
            status,
            completed,
            name,
            start_date,
            sport_name,
        ) in incomplete_contests:
            if self.should_skip(dk_id, draft_group, positions_paid, name, skip_draft_groups):
                continue

            synced = False
            try:
                contest_data, synced = self.sync(
                    dk_id,
                    draft_group,
                    entries,
                    positions_paid,
                    status,
                    completed,
                    name,
                    start_date,
                    skip_draft_groups,
                    writes,
                )
                if contest_data is not None and announce:
                    self.announce_transitions(
                        store, dk_id, name, start_date, sport_name, status, completed, contest_data
                    )
            except Exception:
                logger.exception("Failed to sync contest dk_id=%s", dk_id)
            # Still true when only the announcement raised.
            outcomes.append(synced)

        # Writes are judged apart: an unchanged contest writes nothing, so it cannot vouch for a database.
        return _worked(outcomes, writes)

    @staticmethod
    def should_skip(
        dk_id: int, draft_group: int, positions_paid: int | None, name: str, skip_draft_groups: list[int]
    ) -> bool:
        """Whether an earlier unchanged contest of this draft group already covers this one."""
        if positions_paid is None or draft_group not in skip_draft_groups:
            return False
        logger.debug(
            "skipping %s because we've already updated %d [skipped draft groups %s]",
            name,
            draft_group,
            " ".join(str(dg) for dg in skip_draft_groups),
        )
        return True

    def sync(
        self,
        dk_id: int,
        draft_group: int,
        entries: int,
        positions_paid: int | None,
        status: str,
        completed: int,
        name: str,
        start_date: object,
        skip_draft_groups: list[int],
        writes: list[bool],
    ) -> tuple[dict | None, bool]:
        """Fetch one contest's state and store it if changed; an unchanged contest skips its draft group.

        Returns the state, if the contest has one to announce, and whether the read and any write worked.
        A write's outcome is also added to ``writes``.
        """
        logger.debug(
            "getting contest data for %s [id: %i start: %s dg: %d]",
            name,
            dk_id,
            start_date,
            draft_group,
        )
        contest_data, read = _read_contest_state(self._results, dk_id)
        if contest_data is None:
            return None, read
        logger.debug(
            "existing: status: %s entries: %s positions_paid: %s",
            status,
            entries,
            positions_paid,
        )
        logger.debug(
            "contest_fetched dk_id=%s status=%s completed=%s positions_paid=%s",
            dk_id,
            contest_data["status"],
            contest_data["completed"],
            contest_data["positions_paid"],
        )
        new_status = contest_data["status"]
        new_completed = contest_data["completed"]
        stored = True
        if positions_paid != contest_data["positions_paid"] or status != new_status or completed != new_completed:
            stored = self._db.update_contest(
                dk_id,
                positions_paid=contest_data["positions_paid"],
                status=new_status,
                completed=new_completed,
                now=self._now,
            )
            writes.append(stored)
        else:
            skip_draft_groups.append(draft_group)
        return contest_data, stored

    # ── Live / completed transitions ────────────────────────────────────────

    def announce_transitions(
        self,
        store: NotificationStore,
        dk_id: int,
        name: str,
        start_date: object,
        sport_name: str,
        status: str,
        completed: int,
        contest_data: dict[str, Any],
    ) -> None:
        """Announce a synced contest's new live (primary contest only) or completed state (needs a sender)."""
        sport_choices = self._config.sport_choices
        if sport_name not in sport_choices:
            return
        new_status = contest_data["status"]
        new_completed = contest_data["completed"]
        if self._is_new_primary_live(sport_choices[sport_name], dk_id, status, new_status):
            self._announce_live(store, dk_id, name, start_date, sport_name)
        if self._is_new_completed(status, new_status, completed, new_completed):
            self._announce_completed(store, dk_id, name, start_date, sport_name, contest_data)

    def _is_new_primary_live(self, sport_cls, dk_id, status, new_status) -> bool:
        live_row = self._db.get_live_contest(
            sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=self._now
        )
        return status != "LIVE" and new_status == "LIVE" and bool(live_row and live_row[0] == dk_id)

    @staticmethod
    def _is_new_completed(status, new_status, completed, new_completed) -> bool:
        return (status not in COMPLETED_STATUSES and new_status in COMPLETED_STATUSES) or (
            completed == 0 and new_completed == 1
        )

    def _announce_live(self, store, dk_id, name, start_date, sport_name) -> None:
        logger.info("live transition detected for %s dk_id=%s", sport_name, dk_id)
        if store.has_notification(dk_id, "live"):
            logger.info("live notification already sent for %s dk_id=%s", sport_name, dk_id)
            return
        self._announcer.announce(
            store,
            require_confirmed_vip=True,
            kind="live",
            prefix="Contest started",
            sport_name=sport_name,
            contest_name=name,
            start_date=str(start_date),
            dk_id=dk_id,
            log_label="live",
        )

    def _announce_completed(self, store, dk_id, name, start_date, sport_name, contest_data) -> None:
        if store.has_notification(dk_id, "completed"):
            logger.info("completed notification already sent for %s dk_id=%s", sport_name, dk_id)
            return
        pending = PendingContestEnd(dk_id, self._now, name, str(start_date), sport_name)
        store.mark_end_pending(pending)
        self._end_or_keep_pending(store, pending, contest_data)

    def _end_or_keep_pending(self, store, pending: PendingContestEnd, contest_data) -> None:
        """Announce the end; the contest stays pending for a later run only when the send failed."""
        settled = self._contest_end.announce(
            store,
            dk_id=pending.dk_id,
            name=pending.name,
            start_date=pending.start_date,
            sport_name=pending.sport_name,
            contest_data=contest_data,
        )
        if settled:
            store.clear_end_pending(pending.dk_id)

    def _retry_pending_ends(self, store: NotificationStore, pending_ends: list[PendingContestEnd]) -> None:
        """Try again the "Contest ended" announcements that failed on an earlier run, until the window closes."""
        for pending in pending_ends:
            try:
                self._retry_end(store, pending)
            except Exception:
                logger.exception("Failed to retry the ended announcement for dk_id=%s", pending.dk_id)

    def _retry_end(self, store: NotificationStore, pending: PendingContestEnd) -> None:
        if store.has_notification(pending.dk_id, "completed"):
            store.clear_end_pending(pending.dk_id)
            return
        if self._now - pending.first_seen_at > END_RETRY_WINDOW:
            logger.warning(
                "giving up on the ended announcement for %s dk_id=%s; first seen ended at %s",
                pending.sport_name,
                pending.dk_id,
                pending.first_seen_at.isoformat(),
            )
            store.clear_end_pending(pending.dk_id)
            return
        contest_data = fetch_contest_state(self._results, pending.dk_id)
        if contest_data is None or contest_data["status"] not in COMPLETED_STATUSES:
            return
        logger.info("retrying the ended announcement for %s dk_id=%s", pending.sport_name, pending.dk_id)
        self._end_or_keep_pending(store, pending, contest_data)
