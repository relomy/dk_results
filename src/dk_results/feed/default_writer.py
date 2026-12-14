"""The production sheet writer: real sheets, the Discord bonus sender and the contest DB, wired together."""

from __future__ import annotations

import datetime
import os
from zoneinfo import ZoneInfo

from dfs_common import state
from dfs_common.discord import WebhookSender

from dk_results import clock
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.sheets.sheets_service import sheet_for_sport
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from dk_results.vip_lineups import load_vips


def build_bonus_sender() -> WebhookSender | None:
    notifications_enabled = os.getenv("DISCORD_NOTIFICATIONS_ENABLED", "true").strip().lower() not in {
        "0",
        "false",
        "no",
    }
    if not notifications_enabled:
        return None
    webhook = os.getenv("DISCORD_BONUS_WEBHOOK") or os.getenv("DISCORD_WEBHOOK")
    if not webhook:
        return None
    return WebhookSender(webhook)


def build_default_processor(
    *,
    now: datetime.datetime,
    write_optimal_lineup: bool = True,
    contest_db: ContestDatabase | None = None,
    vips: list[str] | None = None,
) -> SportProcessor:
    """Construct the production writer with its real sheets, bonus sender, VIP list and contest DB."""
    return SportProcessor(
        contest_db=contest_db if contest_db is not None else ContestDatabase(str(state.contests_db_path())),
        sheet_factory=sheet_for_sport,
        bonus_sender=build_bonus_sender(),
        config=SportProcessorConfig(write_optimal_lineup=write_optimal_lineup),
        now=clock.wall(now, ZoneInfo("America/New_York")),
        vips=load_vips() if vips is None else vips,
    )
