import argparse
import datetime
import logging
import sqlite3
from collections.abc import Mapping
from typing import Any

import requests
from dfs_common import state

from dk_results import clock
from dk_results.bot.discord_rest import DiscordRest
from dk_results.completion_processor import CompletionProcessor, CompletionProcessorConfig
from dk_results.config import RuntimeSettings, load_runtime_settings
from dk_results.contest_replay import LIVE_STATE_DIRNAME, has_replay
from dk_results.discord_announcements import SPORT_EMOJI
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.logging import configure_logging
from dk_results.notifications.vip_presence import VipPresence
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore
from dk_results.run_marker import mark_success
from dk_results.vip_lineups import load_vips

logger = logging.getLogger(__name__)


def _sport_choices() -> Mapping[str, type[Sport]]:
    return get_sport_choices()


def _build_discord_sender(settings: RuntimeSettings) -> DiscordRest | None:
    """Build the Discord sender from credentials alone.

    Whether notifications are *enabled* is a separate, explicit decision
    (`RuntimeSettings.discord_notifications_enabled`) injected into the processor; a sender may be
    wired yet held idle by a disabled run.
    """
    if not settings.bot_token or settings.discord_channel_id is None:
        logger.warning("DISCORD_BOT_TOKEN or DISCORD_CHANNEL_ID not set; notifications disabled.")
        return None
    return DiscordRest(settings.bot_token, settings.discord_channel_id)


def _contests_db_path() -> str:
    return str(state.contests_db_path())


class _UnavailableContestResults:
    """A `ContestResultsPort` used when the DraftKings client cannot be built.

    Every read raises, so `CompletionProcessor` degrades exactly as the original
    per-call ``DraftKings()`` construction did: contest-state reads return
    ``None`` and soft-finish evaluation is skipped, while presence stays absent.
    """

    def get_contest_detail(self, dk_id: int, timeout: int | None = None) -> dict[str, Any]:
        raise RuntimeError("DraftKings client unavailable")

    def get_contest_entrants_page(
        self,
        contest_id: int,
        page_no: int,
        timeout: int | None = None,
        session: "requests.Session | None" = None,
    ) -> str:
        raise RuntimeError("DraftKings client unavailable")

    def get_leaderboard(
        self,
        contest_id: int,
        timeout: int | None = None,
        session: "requests.Session | None" = None,
    ) -> dict[str, Any]:
        raise RuntimeError("DraftKings client unavailable")


def _has_replay(dk_id: int) -> bool:
    """Whether the live replay job has a replay of the contest; it shares this job's DFS_STATE_DIR."""
    return has_replay(state.require_state_dir() / LIVE_STATE_DIRNAME, str(dk_id))


def _build_completion_processor(conn, settings: RuntimeSettings, now: datetime.datetime) -> CompletionProcessor:
    """Wire the completion workflow's collaborators for one run."""
    notifications_enabled = settings.discord_notifications_enabled
    sender = _build_discord_sender(settings)
    # Presence and VIP suppression only matter for announcements, which the
    # explicit `notifications_enabled` gate authorizes — resolve them by that
    # flag, not by whether a sender happens to be wired.
    vips = load_vips() if notifications_enabled else []

    try:
        dk_client: DraftKings | None = DraftKings()
    except Exception:
        logger.warning(
            "VIP presence checks disabled; DraftKings client initialization failed",
            exc_info=True,
        )
        dk_client = None

    results = dk_client if dk_client is not None else _UnavailableContestResults()
    presence = (
        VipPresence(dk_client, NotificationStore(conn), ContestDatabase.from_connection(conn), now=now)
        if (notifications_enabled and dk_client is not None)
        else None
    )

    config = CompletionProcessorConfig(
        sport_choices=_sport_choices(),
        warning_schedules=settings.warning_schedules,
        default_warning_schedule=settings.default_warning_schedule,
        sport_emoji=SPORT_EMOJI,
        spreadsheet_id=settings.spreadsheet_id,
        sheet_gid_map=settings.sheet_gid_map,
        vips=vips,
        dashboard_base_url=settings.dashboard_base_url,
        notifications_enabled=notifications_enabled,
        has_replay=_has_replay,
    )

    return CompletionProcessor(
        now=now,
        contest_db=ContestDatabase.from_connection(conn),
        results=results,
        presence=presence,
        sender=sender,
        config=config,
        results_available=dk_client is not None,
    )


def check_contests_for_completion(conn, settings: RuntimeSettings, now: datetime.datetime) -> bool:
    """Advance each contest's completion state and announce its milestones; ``False`` if updates failed."""
    return _build_completion_processor(conn, settings, now).run(conn)


def _build_parser() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(description="Update contest completion state and send contest status notifications.")


def main(argv: list[str] | None = None):
    settings = load_runtime_settings()
    configure_logging()
    argv_list = list(argv) if argv is not None else []
    _build_parser().parse_args(argv_list)
    try:
        db_path = _contests_db_path()
        # ensure_schema is the only definition of the table; run it before the completion job writes,
        # since dkcontests may not have run yet (ADR-0015).
        schema_db = ContestDatabase(db_path)
        try:
            schema_db.ensure_schema()
        finally:
            schema_db.close()
        conn = sqlite3.connect(db_path)
        if check_contests_for_completion(conn, settings, clock.now(datetime.UTC)):
            mark_success("update_contests")
    except sqlite3.Error:
        logger.exception("SQLite error")
    except Exception:
        logger.exception("An unexpected error occurred")


if __name__ == "__main__":
    main()
