"""Milestone message text: ADR-0010's shared builder bound to this run's config.

Pure functions of the config, the milestone facts and a ``now`` datetime (for the
"time left" text).
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any
from zoneinfo import ZoneInfo

from dk_results import clock, discord_announcements
from dk_results.domain.sport import get_sheet_name

if TYPE_CHECKING:
    from dk_results.completion_processor.ports import CompletionProcessorConfig
    from dk_results.discord_announcements import SoftFinishSummary
    from dk_results.persistence.notification_store import VipScan

_EASTERN = ZoneInfo("America/New_York")


def _parse_start_date(start_date: Any) -> datetime.datetime | None:
    if not start_date:
        return None
    if isinstance(start_date, datetime.datetime):
        return start_date
    try:
        return datetime.datetime.fromisoformat(str(start_date))
    except (TypeError, ValueError):
        return None


def relative_time(start_date: str, now: datetime.datetime) -> str | None:
    """Time left until ``start_date`` ("13m"), or ``None`` once it has passed."""
    start_dt = _parse_start_date(start_date)
    if not start_dt:
        return None
    delta = start_dt - clock.wall(now, start_dt.tzinfo)
    if delta.total_seconds() <= 0:
        return None
    return discord_announcements.relative_time_from_seconds(int(delta.total_seconds()))


def _upcoming_start(start_date: str, now: datetime.datetime) -> datetime.datetime | None:
    """The start in Eastern time, or ``None`` once it has passed.

    A stored start is naive system-local time, as the DB queries and `relative_time` read it. The
    conversion changes nothing on the Pi (Eastern) and keeps the "ET" label true elsewhere.
    """
    start_dt = _parse_start_date(start_date)
    if start_dt is None or relative_time(start_date, now) is None:
        return None
    return start_dt.astimezone(_EASTERN)


def sheet_link(config: CompletionProcessorConfig, sport_name: str) -> str | None:
    """The sport's Sheet tab link; ``None`` when the sport has no Sheet tab."""
    sheet_name = get_sheet_name(sport_name)
    if sheet_name is None:
        return None
    return discord_announcements.sheet_link(config.spreadsheet_id, config.sheet_gid_map, sheet_name)


def format_milestone(
    config: CompletionProcessorConfig,
    now: datetime.datetime,
    *,
    prefix: str,
    sport_name: str,
    contest_name: str,
    start_date: str,
    dk_id: int,
    vip_scan: VipScan | None = None,
) -> str:
    """The warning / live / completed message."""
    return discord_announcements.build_milestone_announcement(
        prefix=prefix,
        sport_name=sport_name,
        contest_name=contest_name,
        dk_id=dk_id,
        upcoming_start=_upcoming_start(start_date, now),
        relative_time=relative_time(start_date, now),
        sheet_link_url=sheet_link(config, sport_name),
        dashboard_base_url=config.dashboard_base_url,
        emoji_map=config.sport_emoji,
        vip_names=vip_scan.names if vip_scan else (),
        vips_complete=vip_scan.complete if vip_scan else True,
    )


def format_soft_finish(
    config: CompletionProcessorConfig,
    summary: SoftFinishSummary,
    *,
    sport_name: str,
    contest_name: str,
    dk_id: int,
    is_update: bool = False,
    ended: bool = False,
) -> str:
    """The soft-finish summary, marked "(updated)" when ``is_update``, headed "ended" when ``ended``."""
    return discord_announcements.build_soft_finish_announcement(
        summary,
        sport_name=sport_name,
        contest_name=contest_name,
        dk_id=dk_id,
        is_update=is_update,
        ended=ended,
        has_replay=config.has_replay(dk_id),
        sheet_link_url=sheet_link(config, sport_name),
        dashboard_base_url=config.dashboard_base_url,
        emoji_map=config.sport_emoji,
    )
