"""What announcements and reply cards share: sport emoji, name escaping, links and time text."""

from __future__ import annotations

import datetime
import re
from collections.abc import Mapping

from dk_results.domain.contest import contest_url

DEFAULT_SPORT_EMOJI = "🏟️"
DEFAULT_DASHBOARD_BASE_URL: str | None = None

SPORT_EMOJI: dict[str, str] = {
    "CFB": "🏈",
    "GOLF": "⛳",
    "LOL": "🎮",
    "MLB": "⚾",
    "MMA": "🥊",
    "NAS": "🏎️",
    "NBA": "🏀",
    "NBAShowdown": "🏀",
    "NFL": "🏈",
    "NFLAfternoon": "🏈",
    "NFLEarly": "🏈",
    "NFLShowdown": "🏈",
    "NHL": "🏒",
    "PGAShowdown": "⛳",
    "PGAWeekend": "⛳",
    "SOC": "⚽",
    "TEN": "🎾",
    "USFL": "🏈",
    "XFL": "🏈",
}


def sport_emoji(sport_name: str, overrides: Mapping[str, str] | None = None) -> str:
    """Return the emoji for a sport, or the default marker."""
    table = overrides if overrides is not None else SPORT_EMOJI
    return table.get(sport_name, DEFAULT_SPORT_EMOJI)


_MENTION_RE = re.compile(r"@(everyone|here|[!&]?\d+)")
_MARKDOWN_RE = re.compile(r"([\\*_~`|<>\[\]])")


def _break_mentions(name: str) -> str:
    return _MENTION_RE.sub("@\u200b\\1", name)


def escape_name(name: str) -> str:
    """Make a VIP or contest name show literally: no markdown, and no mention.

    A zero-width space breaks mentions (as ``discord.utils.escape_mentions`` does), since a
    backslash alone does not stop ``@everyone`` and a webhook post carries no ``allowed_mentions``.
    """
    return _MARKDOWN_RE.sub(r"\\\1", _break_mentions(name))


def sheet_link(spreadsheet_id: str | None, sheet_gid_map: Mapping[str, int], sheet_title: str) -> str | None:
    """Build a Discord-safe Google Sheets link, or ``None`` if not configured."""
    if not spreadsheet_id:
        return None
    gid = sheet_gid_map.get(sheet_title)
    if gid is None:
        return None
    return f"<https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit#gid={gid}>"


def dashboard_link(
    sport_name: str, dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL, contest_id: int | None = None
) -> str | None:
    """Build a Discord-safe dk_dashboard Live-view link for a sport key, naming the contest when given."""
    query = "" if contest_id is None else f"?contest={contest_id}"
    return _dashboard_url(dashboard_base_url, f"live/{sport_name.lower()}{query}")


def _dashboard_url(dashboard_base_url: str | None, path: str) -> str | None:
    """A Discord-safe dk_dashboard link, or ``None`` if not configured."""
    if not dashboard_base_url or not dashboard_base_url.strip():
        return None
    return f"<{dashboard_base_url.rstrip('/')}/{path}>"


def replay_link(dk_id: int, dashboard_base_url: str | None) -> str | None:
    """Build a Discord-safe dk_dashboard replay link for one contest."""
    return _dashboard_url(dashboard_base_url, f"my-contests/{dk_id}/replay")


def _contest_url(dk_id: int) -> str:
    return f"<{contest_url(dk_id)}>"


def relative_time_from_seconds(seconds_remaining: int) -> str:
    """Format a non-negative seconds duration into a compact string (e.g. ``"13m"``, ``"1d2h3m"``).

    Callers own parsing the start time, computing ``now``, and deciding whether
    the duration is non-negative (each does so with its own ``datetime`` import,
    which their tests monkeypatch independently) — this only formats the result.
    """
    minutes, sec = divmod(seconds_remaining, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if not parts:
        parts.append(f"{sec}s")
    return "".join(parts)


def _links(*links: tuple[str, str, str | None]) -> str:
    """Join ``(emoji, label, url)`` links, leaving out one that is not configured."""
    return " | ".join(f"{emoji} [{label}]({url})" for emoji, label, url in links if url)


def _clock_text(start: datetime.datetime) -> str:
    """An Eastern start time as ``8:15 PM ET``."""
    return f"{start.hour % 12 or 12}:{start:%M %p} ET"


def _start_text(start: datetime.datetime) -> str:
    """An Eastern start time as ``Thu 8:15 PM ET``."""
    return f"{start:%a} {_clock_text(start)}"
