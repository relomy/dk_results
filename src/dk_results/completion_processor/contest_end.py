"""Contest end: turn the soft-finish message into the ended one, or send a new "ended" message.

`ContestEndAnnouncer.announce` runs once a contest is COMPLETED or CANCELLED. A completed contest
with an editable soft-finish message has that message edited when its results are unchanged, or gets a
new message with the final results, which replaces it, when the top score, cash line or cashed VIPs
changed. Everything else, including a failed edit or results post, gets the links-only "ended" message,
and only for a contest announced as live. `announce` returns whether the contest is settled: ``False``
when a send failed, so the caller retries.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from dk_results.completion_processor.soft_finish import read_soft_finish
from dk_results.discord_announcements import CONTEST_ENDED_PREFIX

if TYPE_CHECKING:
    from dk_results.completion_processor.announcer import MilestoneAnnouncer
    from dk_results.completion_processor.ports import CompletionProcessorConfig
    from dk_results.completion_processor.soft_finish import SoftFinishResult
    from dk_results.notifications.vip_presence import ContestResultsPort
    from dk_results.persistence.contestdatabase import ContestDatabase
    from dk_results.persistence.notification_store import NotificationStore

# The package name: log lines keep the `dk_results.completion_processor` logger.
logger = logging.getLogger(__package__)


class ContestEndAnnouncer:
    """Announces one finished contest (needs a sender)."""

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        results: ContestResultsPort,
        config: CompletionProcessorConfig,
        announcer: MilestoneAnnouncer,
    ) -> None:
        self._db = contest_db
        self._results = results
        self._config = config
        self._announcer = announcer

    def announce(
        self,
        store: NotificationStore,
        *,
        dk_id: int,
        name: str,
        start_date: str,
        sport_name: str,
        contest_data: dict[str, Any],
    ) -> bool:
        """Announce that ``dk_id`` finished, in the state ``contest_data`` reports.

        ``True`` when it is settled: announced, or skipped on purpose (VIPs absent on a soft-finish edit, or
        only the links-only message left and no "live" notification). ``False`` when a send failed, including an
        edit or results post with no "live" notification to allow the links-only fallback.
        """
        ended = None
        if contest_data["status"] == "COMPLETED":
            ended = self._end_soft_finish(
                store, dk_id=dk_id, name=name, start_date=start_date, sport_name=sport_name, contest_data=contest_data
            )
        if ended:
            return True
        if not store.has_notification(dk_id, "live"):
            logger.info(
                "skipping completed notification for %s dk_id=%s; live notification missing",
                sport_name,
                dk_id,
            )
            return ended is None
        try:
            self._announcer.announce(
                store,
                require_confirmed_vip=False,
                kind="completed",
                prefix=CONTEST_ENDED_PREFIX,
                sport_name=sport_name,
                contest_name=name,
                start_date=start_date,
                dk_id=dk_id,
                log_label="completed",
            )
        except Exception:
            logger.warning("could not send the ended message for %s dk_id=%s", sport_name, dk_id, exc_info=True)
            return False
        return True

    def _end_soft_finish(
        self,
        store: NotificationStore,
        *,
        dk_id: int,
        name: str,
        start_date: str,
        sport_name: str,
        contest_data: dict[str, Any],
    ) -> bool | None:
        """End through the soft-finish message.

        ``True`` when settled; ``False`` when it failed; ``None`` when there is no message to end through.
        Both ``False`` and ``None`` leave the contest to the links-only message.
        """
        try:
            soft_finish = store.get_soft_finish_message(dk_id)
            if soft_finish is None or soft_finish.message_id is None:
                return None
            if self._announcer.presence_absent(dk_id, start_date):
                logger.info(
                    "skipping completed notification for %s dk_id=%s; vip_presence suppressed", sport_name, dk_id
                )
                return True
            final = self._read_final(sport_name, dk_id, contest_data)
            if final is None or final.event_key == soft_finish.event_key:
                self._announcer.edit_to_ended(
                    store,
                    None if final is None else final.summary,
                    soft_finish,
                    sport_name=sport_name,
                    contest_name=name,
                    dk_id=dk_id,
                )
                return True
        except Exception:
            logger.warning("could not edit the soft-finish message for %s dk_id=%s", sport_name, dk_id, exc_info=True)
            return False
        try:
            self._announcer.post_ended_results(
                store,
                final.summary,
                event_key=final.event_key,
                replaced=soft_finish,
                sport_name=sport_name,
                contest_name=name,
                dk_id=dk_id,
            )
        except Exception:
            # A timed-out post may have been delivered; a duplicate beats no announcement.
            logger.warning("could not post the final results for %s dk_id=%s", sport_name, dk_id, exc_info=True)
            return False
        return True

    def _read_final(self, sport_name: str, dk_id: int, contest_data: dict[str, Any]) -> SoftFinishResult | None:
        """The finished contest's results, or ``None`` when they cannot be fetched or used."""
        try:
            return read_soft_finish(
                self._results,
                self._db,
                self._config,
                sport_name=self._config.sport_choices[sport_name].name,
                dk_id=dk_id,
                contest_state=contest_data,
                require_payouts=True,
            )
        except Exception:
            logger.warning("final standings unavailable for %s dk_id=%s", sport_name, dk_id, exc_info=True)
            return None
