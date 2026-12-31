"""Soft-finish: the VIP-cash summary for a live contest that is effectively final.

`SoftFinishAnnouncer.run(store)` checks each sport's primary live contest. When
every leaderboard row shows zero time remaining, it sends one summary (top
score, cash line, cashed VIPs) keyed by a hash of that summary, so a changed
summary, even one that changes back, is sent again marked "(updated)", replacing the message before it,
and the one standing never is.
`read_soft_finish` is also how `contest_end` reads a finished contest.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from dk_results.completion_processor.leaderboard_summary import summarize_leaderboard, to_decimal, to_score
from dk_results.completion_processor.sync import fetch_contest_state
from dk_results.draftkings.leaderboard import leaderboard_cash_cents
from dk_results.notifications.vip_presence import vip_key

if TYPE_CHECKING:
    import datetime

    from dk_results.completion_processor.announcer import MilestoneAnnouncer
    from dk_results.completion_processor.ports import CompletionProcessorConfig
    from dk_results.discord_announcements import SoftFinishSummary
    from dk_results.notifications.vip_presence import ContestResultsPort
    from dk_results.persistence.contestdatabase import ContestDatabase
    from dk_results.persistence.notification_store import NotificationStore

# The package name: log lines keep the `dk_results.completion_processor` logger.
logger = logging.getLogger(__package__)


# ── Pure helpers ─────────────────────────────────────────────────────────────


def _is_zero_time_remaining(value: Any) -> bool:
    parsed = to_decimal(value)
    return parsed is not None and parsed == 0


def _soft_finish_eligible(payload: dict[str, Any]) -> bool:
    leader = payload.get("leader")
    last_winning = payload.get("lastWinningEntry")
    leaderboard_rows = payload.get("leaderBoard")
    if not isinstance(leader, dict) or not isinstance(last_winning, dict):
        return False
    if not isinstance(leaderboard_rows, list) or not leaderboard_rows:
        return False
    if not _is_zero_time_remaining(leader.get("timeRemaining")):
        return False
    if not _is_zero_time_remaining(last_winning.get("timeRemaining")):
        return False
    for row in leaderboard_rows:
        if not isinstance(row, dict):
            return False
        if not _is_zero_time_remaining(row.get("timeRemaining")):
            return False
    return True


def _has_payouts(payload: dict[str, Any]) -> bool:
    return any((leaderboard_cash_cents(row) or 0) > 0 for row in payload["leaderBoard"])


def _canonical_score_text(value: Any) -> str | None:
    score = to_score(value)
    return None if score is None else f"{score:.2f}"


def _resolve_soft_finish_scores(leaderboard_payload: dict[str, Any]) -> tuple[str, str] | None:
    leader = leaderboard_payload.get("leader", {})
    last_winning = leaderboard_payload.get("lastWinningEntry", {})
    top_score = _canonical_score_text(leader.get("fantasyPoints"))
    cashing_score = _canonical_score_text(last_winning.get("fantasyPoints"))
    if top_score is None or cashing_score is None:
        return None
    return top_score, cashing_score


def _int_or_none(value: Any) -> int | None:
    return value if type(value) is int else None


def _soft_finish_event_key(
    *,
    sport_name: str,
    dk_id: int,
    top_score: Any,
    cashing_score: Any,
    vips_cashed: list[str],
) -> str:
    """Identity of one summary: a new key resends it, so only scores and the cashed VIP set count.

    Keys are stored; changing the payload would resend every live contest already announced.
    """
    vip_key_payload = sorted({vip_key(name) for name in vips_cashed if vip_key(name)})
    payload = {
        "sport": sport_name.upper(),
        "dk_id": int(dk_id),
        "top_score": _canonical_score_text(top_score),
        "cashing_score": _canonical_score_text(cashing_score),
        "vips_cashed": vip_key_payload,
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
    return f"soft_finish:{digest}"


# ── Reading one contest's results ────────────────────────────────────────────


@dataclass(frozen=True)
class SoftFinishResult:
    """One contest's final results and the key that says whether they changed."""

    summary: SoftFinishSummary
    event_key: str


def read_soft_finish(
    results: ContestResultsPort,
    contest_db: ContestDatabase,
    config: CompletionProcessorConfig,
    *,
    sport_name: str,
    dk_id: int,
    contest_state: dict[str, Any],
    require_payouts: bool = False,
) -> SoftFinishResult | None:
    """Fetch and summarize a final leaderboard; ``None`` while it is unfinished or lacks a score.

    ``require_payouts`` also rejects a board on which no row was paid cash, which would read as
    no VIP cashing.
    """
    leaderboard_payload = results.get_leaderboard(dk_id)
    if not _soft_finish_eligible(leaderboard_payload):
        return None
    if require_payouts and not _has_payouts(leaderboard_payload):
        return None

    scores = _resolve_soft_finish_scores(leaderboard_payload)
    if scores is None:
        return None
    top_score, cashing_score = scores

    summary = summarize_leaderboard(
        leaderboard_payload,
        top_score=top_score,
        cashing_score=cashing_score,
        vips=config.vips,
        places_paid=_int_or_none(contest_state.get("places_paid")),
        entries=_int_or_none(contest_state.get("field_entries")),
        poll=contest_db.get_standings_cash_snapshot(dk_id),
    )

    event_key = _soft_finish_event_key(
        sport_name=sport_name,
        dk_id=dk_id,
        top_score=top_score,
        cashing_score=cashing_score,
        vips_cashed=[vip.name for vip in summary.cashed],
    )
    return SoftFinishResult(summary, event_key)


# ── Module ───────────────────────────────────────────────────────────────────


class SoftFinishAnnouncer:
    """Announces the soft-finish summary of each sport's primary live contest (needs a sender)."""

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        results: ContestResultsPort,
        config: CompletionProcessorConfig,
        announcer: MilestoneAnnouncer,
        now: datetime.datetime,
    ) -> None:
        self._db = contest_db
        self._results = results
        self._config = config
        self._announcer = announcer
        self._now = now

    def run(self, store: NotificationStore) -> None:
        for sport_cls in self._config.sport_choices.values():
            live_row = self._db.get_live_contest(
                sport_cls.name,
                sport_cls.sheet_min_entry_fee,
                sport_cls.keyword,
                now=self._now,
            )
            if not live_row:
                continue
            live_dk_id, live_contest_name, _live_draft_group, _live_positions_paid, live_start_date = live_row
            contest_state = fetch_contest_state(self._results, live_dk_id)
            if not isinstance(contest_state, dict):
                continue

            state_status = contest_state.get("status")
            state_completed = contest_state.get("completed")
            if not isinstance(state_status, str):
                continue
            if type(state_completed) is not int:
                continue
            if state_status != "LIVE" or state_completed != 0:
                continue

            try:
                if self._announcer.presence_absent(live_dk_id, str(live_start_date)):
                    logger.info(
                        "skipping soft-finish notification for %s dk_id=%s; vip_presence=absent",
                        sport_cls.name,
                        live_dk_id,
                    )
                    continue
                self._maybe_announce(
                    store,
                    sport_name=sport_cls.name,
                    contest_name=str(live_contest_name),
                    dk_id=int(live_dk_id),
                    contest_state=contest_state,
                )
            except Exception:
                logger.warning(
                    "soft-finish evaluation failed for %s dk_id=%s",
                    sport_cls.name,
                    live_dk_id,
                    exc_info=True,
                )

    def _already_posted(self, store: NotificationStore, dk_id: int, event_key: str) -> bool:
        """Whether this summary needs no send: it is the one standing, or one that cannot replace it.

        Figures that change back were announced before but no longer stand, so they are sent again. A
        saved message that is out of date because its save failed looks the same, so that resend first
        checks the message can still be saved; otherwise it would repeat on every run.
        """
        saved = store.get_results_message(dk_id)
        if saved is not None and saved.event_key == event_key:
            return True
        if not store.has_notification(dk_id, event_key):
            return False
        return saved is None or not store.save_results_message(dk_id, saved)

    def _maybe_announce(
        self,
        store: NotificationStore,
        *,
        sport_name: str,
        contest_name: str,
        dk_id: int,
        contest_state: dict[str, Any],
    ) -> None:
        result = read_soft_finish(
            self._results,
            self._db,
            self._config,
            sport_name=sport_name,
            dk_id=dk_id,
            contest_state=contest_state,
        )
        if result is None or self._already_posted(store, dk_id, result.event_key):
            return

        self._announcer.announce_soft_finish(
            store,
            result.summary,
            event_key=result.event_key,
            sport_name=sport_name,
            contest_name=contest_name,
            dk_id=dk_id,
        )
