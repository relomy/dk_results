"""Decide each run how a live contest's lineups are asked for, and refresh the extras' stat lines.

VIP lineups are asked for on every run, in pairs. The extras are asked for about every 15 minutes, also in
pairs, and their stat lines are kept in between. A rejected pair returns the contest to single requests and
stops its extras for ``PAIR_COOLDOWN``. Nothing here raises: the extras never cost a run its VIP data.
"""

from __future__ import annotations

import datetime
import enum
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from dfs_common import state as dfs_state

from dk_results.domain.contest_standings import ContestStandings
from dk_results.entry_requests import EntryPort, EntryRequests, describe_error
from dk_results.stat_lines.cover import names_one_player, pick_extra_entries
from dk_results.stat_lines.state import ContestState, StatLine, load_state, purge_old, save_state
from dk_results.vip_lineups import VipLineup, stats_text_by_name, stats_text_of

logger = logging.getLogger(__name__)

STATE_DIRNAME = "stat_lines"
MAX_EXTRA_ENTRIES = 14
# Under three 5-minute runs, so a run that starts a little early still refreshes.
REFRESH_AFTER = datetime.timedelta(minutes=14)
LINE_LIFETIME = datetime.timedelta(minutes=30)
PAIR_COOLDOWN = datetime.timedelta(hours=1)
EXTRA_TIMEOUT_SEC = 10
# Per run, across contests: no new extra request starts after this long, so slow answers cannot hold up the snapshot.
EXTRA_BUDGET_SEC = 20.0


class ExtrasStatus(enum.StrEnum):
    """The ``extras=`` field of the ``lineup_requests`` log line; ``docs/stat-lines.md`` explains each."""

    REFRESHED = "refreshed"
    NOT_DUE = "not_due"
    DISABLED = "disabled"
    NO_VIP_LINEUPS = "no_vip_lineups"
    PAIRS_OFF = "pairs_off"
    REQUEST_FAILED = "request_failed"
    OUT_OF_TIME = "out_of_time"
    STATE_UNSAVED = "state_unsaved"
    FAILED = "failed"


@dataclass
class _Budget:
    """The seconds of extra requests this run has left."""

    monotonic: Callable[[], float]
    left: float = EXTRA_BUDGET_SEC


class StatLines:
    """One run's state directory, extras on/off setting and time allowed for extra requests."""

    def __init__(
        self, directory: Path, *, extras_enabled: bool = True, monotonic: Callable[[], float] = time.monotonic
    ) -> None:
        self._dir = directory
        self._extras_enabled = extras_enabled
        self._budget = _Budget(monotonic)

    @classmethod
    def from_state_dir(cls, *, extras_enabled: bool) -> StatLines | None:
        """Under ``DFS_STATE_DIR``; None (single requests, no extras) when there is no usable state dir."""
        try:
            return cls(dfs_state.require_state_dir() / STATE_DIRNAME, extras_enabled=extras_enabled)
        except (RuntimeError, OSError):
            logger.warning("stat_lines disabled: no usable state dir", exc_info=True)
            return None

    def contest(self, dk: EntryPort, contest_id: int, draft_group: int, now: datetime.datetime) -> ContestLineupRun:
        purge_old(self._dir, now)
        path = self._dir / f"{contest_id}.json"
        return ContestLineupRun(
            path, dk, contest_id, draft_group, now, extras_enabled=self._extras_enabled, budget=self._budget
        )


class ContestLineupRun:
    """One contest in one run: ``vip_requests`` for the VIP lineups, then ``extra_stats``."""

    def __init__(
        self,
        path: Path,
        dk: EntryPort,
        contest_id: int,
        draft_group: int,
        now: datetime.datetime,
        *,
        extras_enabled: bool,
        budget: _Budget,
    ) -> None:
        self._path = path
        self._dk = dk
        self._contest_id = contest_id
        self._draft_group = draft_group
        self._now = now
        self._extras_enabled = extras_enabled
        self._budget = budget
        self._state: ContestState = load_state(path)
        failed_at = self._state.pairs_failed_at
        cooling = failed_at is not None and now - failed_at < PAIR_COOLDOWN
        # Without somewhere to keep a failure, a rejected pair would be sent again every run.
        paired = self._save() and not cooling
        self.vip_requests = EntryRequests(
            dk, draft_group, contest_id=contest_id, paired=paired, on_pair_failure=self._pairs_failed
        )
        self._extra_requests = EntryRequests(
            dk,
            draft_group,
            contest_id=contest_id,
            timeout=EXTRA_TIMEOUT_SEC,
            paired=True,
            on_pair_failure=self._pairs_failed,
        )

    def _save(self) -> bool:
        try:
            save_state(self._path, self._state)
        except OSError:
            logger.warning("stat_lines state not saved contest_id=%s", self._contest_id, exc_info=True)
            return False
        return True

    def _pairs_failed(self) -> None:
        self._state.pairs_failed_at = self._now
        self._save()

    def extra_stats(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> dict[str, str]:
        """The extras' stat lines by player name, refreshed first when due; logs this run's request counts.

        Players the VIP lineups give a stat line for are left to them.
        """
        status, lines = ExtrasStatus.FAILED, {}
        try:
            status = self._refresh_if_due(standings, vip_lineups)
            if status is not ExtrasStatus.DISABLED:
                given = stats_text_of(list(vip_lineups))
                lines = {
                    name: line.text
                    for name, line in self._state.lines.items()
                    if self._is_fresh(line) and name not in given and names_one_player(standings, name)
                }
        except Exception as error:  # noqa: BLE001 (the extras never cost a run its VIP data)
            logger.warning("stat_lines extras failed contest_id=%s error=%s", self._contest_id, describe_error(error))
        self._log(status, len(lines))
        return lines

    def _is_fresh(self, line: StatLine) -> bool:
        return self._now - line.read_at < LINE_LIFETIME

    def _refresh_if_due(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> ExtrasStatus:
        if not self._extras_enabled:
            return ExtrasStatus.DISABLED
        if not vip_lineups:
            return ExtrasStatus.NO_VIP_LINEUPS
        if not self.vip_requests.paired:
            return ExtrasStatus.PAIRS_OFF
        tried_at = self._state.extras_tried_at
        if tried_at is not None and self._now - tried_at < REFRESH_AFTER:
            return ExtrasStatus.NOT_DUE
        # Not marked as tried, so the next run asks.
        if self._budget.left <= 0:
            return ExtrasStatus.OUT_OF_TIME
        # Saved before asking, so a run that dies here is not followed by another attempt 5 minutes later.
        self._state.extras_tried_at = self._now
        self._state.lines = {name: line for name, line in self._state.lines.items() if self._is_fresh(line)}
        if not self._save():
            return ExtrasStatus.STATE_UNSAVED
        return self._refresh(standings)

    def _refresh(self, standings: ContestStandings) -> ExtrasStatus:
        started = self._budget.monotonic()
        entry_keys = pick_extra_entries(standings, cap=MAX_EXTRA_ENTRIES)
        payloads: dict = {}
        status = ExtrasStatus.REFRESHED
        for chunk in self._extra_requests.chunks(entry_keys):
            if self._budget.monotonic() - started >= self._budget.left:
                status = ExtrasStatus.OUT_OF_TIME
                break
            try:
                payloads.update(self._extra_requests.fetch_once(chunk))
            except Exception:  # noqa: BLE001 (logged by the request)
                status = ExtrasStatus.REQUEST_FAILED  # not retried this run
                break
        self._budget.left -= self._budget.monotonic() - started
        read = stats_text_by_name(payloads, standings.slot_listings)
        self._state.lines.update({name: StatLine(text, self._now) for name, text in read.items()})
        self._save()
        return status

    def _log(self, status: ExtrasStatus, line_count: int) -> None:
        vip, extra = self.vip_requests.counts, self._extra_requests.counts
        logger.info(
            "lineup_requests contest_id=%s vip_requests=%d vip_asked=%d vip_returned=%d vip_failures=%d "
            "extra_requests=%d extra_asked=%d extra_returned=%d extra_failures=%d extras=%s extra_lines=%d",
            self._contest_id,
            vip.requests,
            vip.asked,
            vip.returned,
            vip.failures,
            extra.requests,
            extra.asked,
            extra.returned,
            extra.failures,
            status,
            line_count,
        )
