"""`CompletionProcessor`: builds the workflow's collaborators and runs them in order."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING

from dk_results.completion_processor.announcer import MilestoneAnnouncer
from dk_results.completion_processor.contest_end import ContestEndAnnouncer
from dk_results.completion_processor.soft_finish import SoftFinishAnnouncer
from dk_results.completion_processor.sync import ContestSync
from dk_results.completion_processor.warnings import WarningScheduler
from dk_results.notifications.vip_scan import VipScanner
from dk_results.persistence.notification_store import NotificationStore

if TYPE_CHECKING:
    from dk_results.completion_processor.ports import (
        CompletionProcessorConfig,
        MilestoneSenderPort,
        PresenceOracle,
    )
    from dk_results.notifications.vip_presence import ContestResultsPort
    from dk_results.persistence.contestdatabase import ContestDatabase


class CompletionProcessor:
    """
    Coordinates the full contest-completion workflow for one run.

    Construction-time dependencies are injected. ``run(conn)`` performs, in
    order:

      0. VIP scan   — save who is in each contest locking today (needs VIPs)
      1. warnings   — starting-soon announcements per sport (needs a sender)
      2. sync       — advance each incomplete contest's stored state, and
                      announce live / completed transitions (announce needs a sender)
      3. soft-finish — announce a VIP-cash summary for effectively-final contests

    Idempotent: every announcement is recorded in `NotificationStore` and never
    sent twice. Contest-state sync runs even without a sender.

    ``now`` (tz-aware) is the run's time: warning windows, "time left" text and the stamp on a stored
    contest update.
    Suppression policy: see `MilestoneAnnouncer`.
    """

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        results: ContestResultsPort,
        presence: PresenceOracle | None,
        sender: MilestoneSenderPort | None,
        config: CompletionProcessorConfig,
        now: datetime.datetime,
        results_available: bool = True,
    ) -> None:
        self._results_available = results_available
        self._results = results
        self._presence = presence
        self._sender = sender
        self._config = config
        self._announcer = MilestoneAnnouncer(sender=sender, presence=presence, config=config, now=now)
        self._warnings = WarningScheduler(contest_db=contest_db, config=config, announcer=self._announcer, now=now)
        contest_end = ContestEndAnnouncer(
            contest_db=contest_db, results=results, config=config, announcer=self._announcer
        )
        self._contest_sync = ContestSync(
            contest_db=contest_db,
            results=results,
            config=config,
            announcer=self._announcer,
            contest_end=contest_end,
            now=now,
        )
        self._soft_finish = SoftFinishAnnouncer(
            contest_db=contest_db, results=results, config=config, announcer=self._announcer, now=now
        )
        self._vip_scan = VipScanner(
            contest_db=contest_db, results=results, sport_choices=config.sport_choices, vips=config.vips, now=now
        )

    def run(self, conn) -> bool:
        """Advance and announce every tracked contest's milestones.

        ``False`` when contest updates did not work: no DraftKings client (``results_available``),
        or see `ContestSync.run`. Announcement failures do not count.
        """
        store = NotificationStore(conn)

        self._vip_scan.run(store)

        if self._announcing:
            self._warnings.run(store)

        synced = self._contest_sync.run(store, announce=self._announcing)

        if self._announcing:
            self._soft_finish.run(store)

        return synced and self._results_available

    @property
    def _announcing(self) -> bool:
        """Whether milestone announcements may be sent this run.

        Two independent inputs must both hold: notifications are explicitly
        enabled (``notifications_enabled``) and a sender is wired. Contest-state
        sync runs regardless; only sends are gated.
        """
        return self._config.notifications_enabled and self._sender is not None
