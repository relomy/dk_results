"""Decide each run how a contest's lineups are asked for, and read the extras' stat lines.

While a contest is live, VIP lineups are asked for on every run, in pairs, and the extras about every 15 minutes,
also in pairs, with their stat lines kept in between. Once it completes, the extras get one final read, in at most
two attempts. A failed pair returns the contest to single requests and stops its extras: for ``REJECTED_COOLDOWN``,
or ``TIMEOUT_COOLDOWN`` after a timeout. Nothing here raises: the extras never cost a run its VIP data.
"""

from __future__ import annotations

import copy
import datetime
import enum
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from dfs_common import state as dfs_state

from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.game_status import classify_game_status
from dk_results.entry_requests import PAIR, EntryPort, EntryRequests, describe_error
from dk_results.stat_lines.cover import names_one_player, pick_extra_entries
from dk_results.stat_lines.state import ContestState, StatLine, copy_cooldowns, load_state, purge_old, save_state
from dk_results.vip_lineups import VipLineup, stats_text_by_name, stats_text_of

logger = logging.getLogger(__name__)

STATE_DIRNAME = "stat_lines"
MAX_EXTRA_ENTRIES = 14
FINAL_READ_ATTEMPTS = 2
# Seven pairs, plus one failed request that the second attempt makes up for.
FINAL_READ_REQUESTS = 8
# Under three 5-minute runs, so a run that starts a little early still refreshes.
REFRESH_AFTER = datetime.timedelta(minutes=14)
# How long a line read before the player's game finished is shown without a newer read.
LINE_LIFETIME = datetime.timedelta(minutes=30)
REJECTED_COOLDOWN = datetime.timedelta(hours=1)
TIMEOUT_COOLDOWN = datetime.timedelta(minutes=15)
EXTRA_TIMEOUT_SEC = 10
# Per run, across contests: no new extra request starts after this long, so slow answers cannot hold up the snapshot.
EXTRA_BUDGET_SEC = 20.0


class ExtrasStatus(enum.StrEnum):
    """The ``extras=`` field of the ``lineup_requests`` log line; ``docs/stat-lines.md`` explains each."""

    REFRESHED = "refreshed"
    NOT_DUE = "not_due"
    DONE = "done"
    DISABLED = "disabled"
    NO_VIP_LINEUPS = "no_vip_lineups"
    PAIRS_OFF = "pairs_off"
    REQUEST_FAILED = "request_failed"
    OUT_OF_TIME = "out_of_time"
    STATE_UNSAVED = "state_unsaved"
    FAILED = "failed"


class LineupRun(Protocol):
    """One contest in one run: ``vip_requests`` for the VIP lineups, then ``extra_stats``."""

    vip_requests: EntryRequests | None

    def extra_stats(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> dict[str, str]: ...


class NoLineupRun:
    """A contest without stat lines: single VIP requests and no extras."""

    vip_requests: EntryRequests | None = None

    def extra_stats(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> dict[str, str]:
        return {}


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
        self._completed_dk: EntryPort | None = None

    @classmethod
    def from_state_dir(cls, *, extras_enabled: bool) -> StatLines | None:
        """Under ``DFS_STATE_DIR``; None (single requests, no extras) when there is no usable state dir."""
        try:
            return cls(dfs_state.require_state_dir() / STATE_DIRNAME, extras_enabled=extras_enabled)
        except (RuntimeError, OSError):
            logger.warning("stat_lines disabled: no usable state dir", exc_info=True)
            return None

    @classmethod
    def for_recording(cls, directory: Path, *, extras_enabled: bool) -> StatLines:
        """Over the empty ``directory``, honouring the saved pair cooldowns without writing back to them.

        Nothing else is copied, so every line a recording shows comes from a call the recording holds.
        """
        try:
            copy_cooldowns(dfs_state.require_state_dir() / STATE_DIRNAME, directory)
        except (RuntimeError, OSError):
            logger.warning("stat_lines cooldowns not copied", exc_info=True)
        return cls(directory, extras_enabled=extras_enabled)

    def completed_fills(self, dk: EntryPort) -> StatLines:
        """These stat lines for completed contests, reading through ``dk``, which must not cache what it answers.

        The time budget is shared with the live contests.
        """
        fills = copy.copy(self)
        fills._completed_dk = dk
        return fills

    def contest(self, dk: EntryPort, contest_id: int, draft_group: int, now: datetime.datetime) -> LineupRun:
        purge_old(self._dir, now)
        path = self._dir / f"{contest_id}.json"
        kind = _LiveRun if self._completed_dk is None else _FinalRun
        return kind(
            path,
            self._completed_dk or dk,
            contest_id,
            draft_group,
            now,
            extras_enabled=self._extras_enabled,
            budget=self._budget,
        )


class _ContestRun:
    """The state, extra requests and log line that live and completed contests share."""

    completed: bool
    vip_requests: EntryRequests | None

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
        # Without somewhere to keep a failure, a rejected pair would be sent again every run.
        cooling = self._within(self._state.pairs_rejected_at, REJECTED_COOLDOWN) or self._within(
            self._state.pairs_timed_out_at, TIMEOUT_COOLDOWN
        )
        self._paired = self._save() and not cooling
        self._extra_requests = EntryRequests(
            dk,
            draft_group,
            contest_id=contest_id,
            timeout=EXTRA_TIMEOUT_SEC,
            paired=True,
            on_pair_failure=self._pairs_failed,
        )

    def _within(self, then: datetime.datetime | None, span: datetime.timedelta) -> bool:
        """False for a time in the future too: the clock has stepped back and nothing is known."""
        return then is not None and datetime.timedelta() <= self._now - then < span

    def _save(self) -> bool:
        try:
            save_state(self._path, self._state)
        except OSError:
            logger.warning("stat_lines state not saved contest_id=%s", self._contest_id, exc_info=True)
            return False
        return True

    def _pairs_failed(self, timed_out: bool) -> None:
        if timed_out:
            self._state.pairs_timed_out_at = self._now
        else:
            self._state.pairs_rejected_at = self._now
        self._save()

    def _pairs_are_off(self) -> bool:
        return not (self._vip_requests_paired() and self._paired)

    def _vip_requests_paired(self) -> bool:
        return self.vip_requests is None or self.vip_requests.paired

    def extra_stats(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> dict[str, str]:
        """The extras' stat lines by player name, read first when due; logs this run's request counts.

        Players the VIP lineups give a stat line for are left to them.
        """
        status, lines = ExtrasStatus.FAILED, {}
        try:
            status = self._read_if_due(standings, vip_lineups)
            if status is not ExtrasStatus.DISABLED:
                given = stats_text_of(list(vip_lineups))
                lines = {
                    name: line.text
                    for name, line in self._state.lines.items()
                    if self._shows(line) and name not in given and names_one_player(standings, name)
                }
        except Exception as error:  # noqa: BLE001 (the extras never cost a run its VIP data)
            logger.warning("stat_lines extras failed contest_id=%s error=%s", self._contest_id, describe_error(error))
        self._log(status, len(lines))
        return lines

    def _shows(self, line: StatLine) -> bool:
        raise NotImplementedError

    def _read_if_due(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> ExtrasStatus:
        raise NotImplementedError

    def _is_final(self, standings: ContestStandings, name: str) -> bool:
        raise NotImplementedError

    def _before_request(self) -> bool:
        """Whether the next extra request may go."""
        return True

    def _read(self, standings: ContestStandings, entry_keys: Sequence[str]) -> ExtrasStatus:
        """Ask for ``entry_keys`` until one request fails or the run's time is up; keep the lines answered."""
        started = self._budget.monotonic()
        payloads: dict = {}
        status = ExtrasStatus.REFRESHED
        for chunk in self._extra_requests.chunks(entry_keys):
            if self._budget.monotonic() - started >= self._budget.left:
                status = ExtrasStatus.OUT_OF_TIME
                break
            if not self._before_request():
                status = ExtrasStatus.STATE_UNSAVED
                break
            try:
                payloads.update(self._extra_requests.fetch_once(chunk))
            except Exception:  # noqa: BLE001 (logged by the request)
                status = ExtrasStatus.REQUEST_FAILED  # not retried this run
                break
        self._budget.left -= self._budget.monotonic() - started
        read = stats_text_by_name(payloads, standings.slot_listings)
        self._state.lines.update(
            {name: StatLine(text, self._now, self._is_final(standings, name)) for name, text in read.items()}
        )
        self._save()
        return status

    def _log(self, status: ExtrasStatus, line_count: int) -> None:
        vip = self.vip_requests.counts if self.vip_requests is not None else None
        extra = self._extra_requests.counts
        logger.info(
            "lineup_requests contest_id=%s completed=%s vip_requests=%d vip_asked=%d vip_returned=%d vip_failures=%d "
            "extra_requests=%d extra_asked=%d extra_returned=%d extra_failures=%d extras=%s extra_lines=%d",
            self._contest_id,
            str(self.completed).lower(),
            vip.requests if vip else 0,
            vip.asked if vip else 0,
            vip.returned if vip else 0,
            vip.failures if vip else 0,
            extra.requests,
            extra.asked,
            extra.returned,
            extra.failures,
            status,
            line_count,
        )


class _LiveRun(_ContestRun):
    completed = False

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
        super().__init__(path, dk, contest_id, draft_group, now, extras_enabled=extras_enabled, budget=budget)
        self.vip_requests = EntryRequests(
            dk, draft_group, contest_id=contest_id, paired=self._paired, on_pair_failure=self._pairs_failed
        )

    def _shows(self, line: StatLine) -> bool:
        age = self._now - line.read_at
        return datetime.timedelta() <= age and (line.final or age < LINE_LIFETIME)

    def _is_final(self, standings: ContestStandings, name: str) -> bool:
        player = standings.players.get(name)
        return player is not None and classify_game_status(player.game_info).remaining is False

    def _read_if_due(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> ExtrasStatus:
        if not self._extras_enabled:
            return ExtrasStatus.DISABLED
        if not vip_lineups:
            return ExtrasStatus.NO_VIP_LINEUPS
        if self._pairs_are_off():
            return ExtrasStatus.PAIRS_OFF
        if self._within(self._state.extras_tried_at, REFRESH_AFTER):
            return ExtrasStatus.NOT_DUE
        # Not marked as tried, so the next run asks.
        if self._budget.left <= 0:
            return ExtrasStatus.OUT_OF_TIME
        # Saved before asking, so a run that dies here is not followed by another attempt 5 minutes later.
        self._state.extras_tried_at = self._now
        self._state.lines = {name: line for name, line in self._state.lines.items() if self._shows(line)}
        if not self._save():
            return ExtrasStatus.STATE_UNSAVED
        return self._read(standings, pick_extra_entries(standings, cap=MAX_EXTRA_ENTRIES))


class _FinalRun(_ContestRun):
    """A completed contest: only lines that cannot change are shown, and VIPs are asked for as without stat lines."""

    completed = True
    vip_requests = None

    def _shows(self, line: StatLine) -> bool:
        return line.final

    def _is_final(self, standings: ContestStandings, name: str) -> bool:
        return True

    def _why_not_now(self, vip_lineups: Sequence[VipLineup]) -> ExtrasStatus | None:
        state = self._state
        if not self._extras_enabled:
            return ExtrasStatus.DISABLED
        if not vip_lineups:
            return ExtrasStatus.NO_VIP_LINEUPS
        spent = state.final_attempts >= FINAL_READ_ATTEMPTS or state.final_requests >= FINAL_READ_REQUESTS
        if state.final_done or spent:
            return ExtrasStatus.DONE
        # Waiting costs no attempt.
        if self._pairs_are_off():
            return ExtrasStatus.PAIRS_OFF
        if self._budget.left <= 0:
            return ExtrasStatus.OUT_OF_TIME
        return None

    def _read_if_due(self, standings: ContestStandings, vip_lineups: Sequence[VipLineup]) -> ExtrasStatus:
        why_not = self._why_not_now(vip_lineups)
        if why_not is not None:
            return why_not
        state = self._state
        left = FINAL_READ_REQUESTS - state.final_requests
        have = frozenset(name for name, line in state.lines.items() if line.final)
        entry_keys = pick_extra_entries(standings, cap=min(MAX_EXTRA_ENTRIES, PAIR * left), have=have)
        if not entry_keys:
            state.final_done = True
            self._save()
            return ExtrasStatus.DONE
        state.final_attempts += 1
        if not self._save():
            return ExtrasStatus.STATE_UNSAVED
        status = self._read(standings, entry_keys)
        if status is ExtrasStatus.REFRESHED:
            state.final_done = True
            self._save()
        elif status is ExtrasStatus.OUT_OF_TIME:
            # A slow run costs no attempt; the requests it sent still count.
            state.final_attempts -= 1
            self._save()
        return status

    def _before_request(self) -> bool:
        # Counted and saved before it goes, so the limit holds even if the run dies.
        self._state.final_requests += 1
        return self._save()
