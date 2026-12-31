"""Milestone sends: the suppression policy, then send and record.

`MilestoneAnnouncer` owns everything between "this milestone is due" and "it is
in Discord and in `NotificationStore`": which presence verdict suppresses the
send (ADR-0008), the message (`messages`), the send and the record. Callers keep
the "already announced?" gate, whose wording differs per milestone.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from dk_results import discord_announcements
from dk_results.completion_processor import messages
from dk_results.notifications.vip_presence import VIP_ABSENT, VIP_PRESENT, VIP_UNKNOWN_CAPPED
from dk_results.persistence.notification_store import SoftFinishMessage

if TYPE_CHECKING:
    import datetime

    from dk_results.completion_processor.ports import (
        CompletionProcessorConfig,
        MilestoneSenderPort,
        PresenceOracle,
    )
    from dk_results.discord_announcements import SoftFinishSummary
    from dk_results.persistence.notification_store import NotificationStore, VipScan

# The package name: log lines keep the `dk_results.completion_processor` logger.
logger = logging.getLogger(__package__)


class MilestoneAnnouncer:
    """Presence-gated, recorded sends for one run's milestones.

    Suppression policy: warning and live require a confirmed VIP
    (``require_confirmed_vip=True``, see `_presence_blocks_start`); completed
    and soft-finish suppress only on ``absent`` (see `presence_absent`).
    """

    def __init__(
        self,
        *,
        sender: MilestoneSenderPort | None,
        presence: PresenceOracle | None,
        config: CompletionProcessorConfig,
        now: datetime.datetime,
    ) -> None:
        self._sender = sender
        self._presence = presence
        self._config = config
        self._now = now

    # ── Suppression policy ──────────────────────────────────────────────────

    def presence_absent(self, dk_id: int, start_date: str) -> bool:
        """Whether presence is ``absent`` (suppress); ``unknown`` allows the send.

        The original, looser policy — still used by completed and soft-finish.
        """
        if self._presence is None:
            return False
        return self._presence.verdict(dk_id, start_date, self._config.vips) == VIP_ABSENT

    def _presence_blocks_start(self, dk_id: int, start_date: str) -> bool:
        """Stricter gate for warning/live: require a confirmed VIP to announce.

        Only ``present`` and ``unknown_capped`` (a field too large to fully
        scan — structural, not a resolved verdict) let the send through.
        ``absent`` and any other ``unknown`` suppress, with no retry: a later,
        independent check (e.g. the next warning-schedule entry) gets its own
        fresh verdict, but nothing here holds a contest in limbo waiting for
        one.
        """
        if self._presence is None:
            return False
        verdict = self._presence.verdict(dk_id, start_date, self._config.vips)
        return verdict not in (VIP_PRESENT, VIP_UNKNOWN_CAPPED)

    # ── Sends ───────────────────────────────────────────────────────────────

    def announce(
        self,
        store: NotificationStore,
        *,
        require_confirmed_vip: bool,
        kind: str,
        prefix: str,
        sport_name: str,
        contest_name: str,
        start_date: str,
        dk_id: int,
        log_label: str,
        log_suffix: str = "",
        vip_scan: VipScan | None = None,
    ) -> None:
        """Presence-gated send + record of one warning, live or completed milestone.

        ``require_confirmed_vip`` picks the policy: warning/live pass ``True``,
        completed passes ``False``. A suppressed send records nothing.
        """
        assert self._sender is not None
        suppresses = self._presence_blocks_start if require_confirmed_vip else self.presence_absent
        if suppresses(dk_id, start_date):
            logger.info(
                "skipping %s notification for %s dk_id=%s%s; vip_presence suppressed",
                log_label,
                sport_name,
                dk_id,
                log_suffix,
            )
            return
        message = self.format_milestone(prefix, sport_name, contest_name, start_date, dk_id, vip_scan)
        logger.info("sending %s notification for %s dk_id=%s%s", log_label, sport_name, dk_id, log_suffix)
        self._sender.send_message(message)
        store.record_notification(dk_id, kind, self._now)
        logger.info("%s notification stored for %s dk_id=%s%s", log_label, sport_name, dk_id, log_suffix)

    def announce_soft_finish(
        self,
        store: NotificationStore,
        summary: SoftFinishSummary,
        *,
        event_key: str,
        sport_name: str,
        contest_name: str,
        dk_id: int,
    ) -> None:
        """Send + record one soft-finish summary, marked "(updated)" after the first, replacing the last one."""
        assert self._sender is not None
        replaced = store.get_soft_finish_message(dk_id)
        message = messages.format_soft_finish(
            self._config,
            summary,
            sport_name=sport_name,
            contest_name=contest_name,
            dk_id=dk_id,
            is_update=store.has_any_soft_finish_notification(dk_id),
        )
        message_id = self._sender.post_message(message)
        store.record_notification(dk_id, event_key, self._now)
        self._keep_results_message(store, dk_id, SoftFinishMessage(message_id, event_key, message), replaced)

    def post_ended_results(
        self,
        store: NotificationStore,
        summary: SoftFinishSummary,
        *,
        event_key: str,
        replaced: SoftFinishMessage,
        sport_name: str,
        contest_name: str,
        dk_id: int,
    ) -> None:
        """Send the final results as a new "ended" message, record the contest as completed and delete ``replaced``."""
        assert self._sender is not None
        message = messages.format_soft_finish(
            self._config, summary, sport_name=sport_name, contest_name=contest_name, dk_id=dk_id, ended=True
        )
        logger.info("sending completed results for %s dk_id=%s", sport_name, dk_id)
        message_id = self._sender.post_message(message)
        store.record_notification(dk_id, "completed", self._now)
        self._keep_results_message(store, dk_id, SoftFinishMessage(message_id, event_key, message), replaced)

    def _keep_results_message(
        self,
        store: NotificationStore,
        dk_id: int,
        posted: SoftFinishMessage,
        replaced: SoftFinishMessage | None,
    ) -> None:
        """Save the results message just posted, then delete the one it replaces.

        The old message stays when the new one has no id or was not saved. Nothing here raises for a
        failed delete: the new message is out, so the caller must not send it again.
        """
        assert self._sender is not None
        saved = store.save_soft_finish_message(dk_id, posted)
        if not saved or posted.message_id is None or replaced is None or replaced.message_id is None:
            return
        try:
            self._sender.delete_message(replaced.message_id)
        except Exception:
            logger.warning(
                "could not delete the replaced results message %s for dk_id=%s",
                replaced.message_id,
                dk_id,
                exc_info=True,
            )

    def edit_to_ended(
        self,
        store: NotificationStore,
        summary: SoftFinishSummary | None,
        soft_finish: SoftFinishMessage,
        *,
        sport_name: str,
        contest_name: str,
        dk_id: int,
    ) -> None:
        """Turn the soft-finish message into the "ended" one, then record the contest as completed.

        ``summary`` holds the final figures; with ``None`` only the heading changes. Raises when the
        edit did not take effect, recording nothing.
        """
        assert self._sender is not None
        assert soft_finish.message_id is not None
        if summary is None:
            message = discord_announcements.mark_ended(soft_finish.content)
        else:
            message = messages.format_soft_finish(
                self._config, summary, sport_name=sport_name, contest_name=contest_name, dk_id=dk_id, ended=True
            )
        self._sender.edit_message(soft_finish.message_id, message)
        store.record_notification(dk_id, "completed", self._now)
        logger.info("soft-finish message edited to completed for %s dk_id=%s", sport_name, dk_id)

    def format_milestone(
        self,
        prefix: str,
        sport_name: str,
        contest_name: str,
        start_date: str,
        dk_id: int,
        vip_scan: VipScan | None = None,
    ) -> str:
        return messages.format_milestone(
            self._config,
            self._now,
            prefix=prefix,
            sport_name=sport_name,
            contest_name=contest_name,
            start_date=start_date,
            dk_id=dk_id,
            vip_scan=vip_scan,
        )
