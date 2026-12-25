"""Shared Discord announcement chrome for the six push-notification kinds.

Every automated contest announcement — contest-warning, live, completed,
soft-finish, bonus-achievement, double-up-found — goes through one of the
``build_*`` functions here, so the visual chrome (sport emoji, header line,
bulleted detail lines, links line) is assembled once and reused. Each
builder accepts only the fields relevant to its kind; there is no shared
schema forcing empty placeholders.

``DISCORD_ROLE_MAP`` and ``SPORT_EMOJI`` live here too, alongside the chrome
that reads them, rather than staying isolated in their own modules.

Named ``discord_announcements`` rather than a ``discord/`` package: the repo's
test harness (``tests/conftest.py``) puts ``src/dk_results`` on ``sys.path``,
and a same-named ``discord`` package there would shadow the real, pip-installed
``discord.py`` library that ``bot/discord_bot.py`` imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import datetime
    from decimal import Decimal

    from dk_results.domain.contest import Contest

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
    "NFLShowdown": "🏈",
    "NHL": "🏒",
    "PGAShowdown": "⛳",
    "PGAWeekend": "⛳",
    "SOC": "⚽",
    "TEN": "🎾",
    "USFL": "🏈",
    "XFL": "🏈",
}

# Sport -> (emoji, role mention). Also doubles as the double-up-found
# announcement's eligibility gate: a sport absent from this map gets no
# double-up announcement at all. Intentional, existing behavior.
DISCORD_ROLE_MAP: dict[str, tuple[str, str]] = {
    "NBA": (":basketball:", "<@&1034206287153594470>"),
    "CFB": (":football:", "<@&1034214536544268439>"),
    "GOLF": (":golf:", "<@&1040014001452630046>"),
    "NFLShowdown": ("<:stonks:858081117876518964>", "<@&1312478274085191770>"),
}


def sport_emoji(sport_name: str, overrides: Mapping[str, str] | None = None) -> str:
    """Return the emoji for a sport, or the default marker."""
    table = overrides if overrides is not None else SPORT_EMOJI
    return table.get(sport_name, DEFAULT_SPORT_EMOJI)


_MENTION_RE = re.compile(r"@(everyone|here|[!&]?\d+)")
_MARKDOWN_RE = re.compile(r"([\\*_~`|<>\[\]])")


def escape_name(name: str) -> str:
    """Make a VIP or contest name show literally: no markdown, and no mention.

    A zero-width space breaks mentions (as ``discord.utils.escape_mentions`` does), since a
    backslash alone does not stop ``@everyone`` and a webhook post carries no ``allowed_mentions``.
    """
    return _MARKDOWN_RE.sub(r"\\\1", _MENTION_RE.sub("@\u200b\\1", name))


def sheet_link(spreadsheet_id: str | None, sheet_gid_map: Mapping[str, int], sheet_title: str) -> str | None:
    """Build a Discord-safe Google Sheets link, or ``None`` if not configured."""
    if not spreadsheet_id:
        return None
    gid = sheet_gid_map.get(sheet_title)
    if gid is None:
        return None
    return f"<https://docs.google.com/spreadsheets/d/{spreadsheet_id}/edit#gid={gid}>"


def dashboard_link(sport_name: str, dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL) -> str | None:
    """Build a Discord-safe dk_dashboard Live-view link for a sport key."""
    if not dashboard_base_url or not dashboard_base_url.strip():
        return None
    return f"<{dashboard_base_url.rstrip('/')}/live/{sport_name.lower()}>"


def _contest_url(dk_id: int) -> str:
    return f"<https://www.draftkings.com/contest/gamecenter/{dk_id}#/>"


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


NO_LINKS_PART = "📊 Sheet: n/a"


def dk_and_links_parts(
    dk_id: int,
    sport_name: str,
    sheet_link_url: str | None,
    dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL,
) -> tuple[str, str]:
    """Return the (DK, Dashboard-and-Sheet) detail-line strings, unbulleted.

    The bot replies' link format (`!contests`, `!live`); the pushed milestones use
    :func:`_links_line`.

    The dashboard link shows whenever a dashboard is configured, even for a
    sport with no sheet; ``Sheet: n/a`` shows only when neither link exists.
    """
    parts = []
    dashboard_url = dashboard_link(sport_name, dashboard_base_url)
    if dashboard_url:
        parts.append(f"📈 Dashboard: [{sport_name}]({dashboard_url})")
    if sheet_link_url:
        parts.append(f"📊 Sheet: [{sport_name}]({sheet_link_url})")
    links_part = " | ".join(parts) or NO_LINKS_PART
    return f"🔗 DK: [{dk_id}]({_contest_url(dk_id)})", links_part


def _header(prefix: str, sport_name: str, contest_name: str, emoji_map: Mapping[str, str] | None = None) -> str:
    return f"{prefix}: {sport_emoji(sport_name, emoji_map)} {sport_name} — {contest_name}"


def _assemble(header: str, detail_lines: Sequence[str]) -> str:
    return "\n".join([header, *(f"• {line}" for line in detail_lines)])


def _links_line(dk_id: int, sport_name: str, sheet_link_url: str | None, dashboard_base_url: str | None) -> str:
    """The pushed milestones' last line: short labels, leaving out a link that is not configured."""
    links = [
        ("🔗", "DK", _contest_url(dk_id)),
        ("📈", "Dashboard", dashboard_link(sport_name, dashboard_base_url)),
        ("📊", "Sheet", sheet_link_url),
    ]
    return " | ".join(f"{emoji} [{label}]({url})" for emoji, label, url in links if url)


def _start_text(start: datetime.datetime) -> str:
    """An Eastern start time as ``Thu 8:15 PM ET``."""
    return f"{start:%a} {start.hour % 12 or 12}:{start:%M %p} ET"


def build_milestone_announcement(
    *,
    prefix: str,
    sport_name: str,
    contest_name: str,
    dk_id: int,
    upcoming_start: datetime.datetime | None = None,
    relative_time: str | None = None,
    sheet_link_url: str | None = None,
    dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL,
    emoji_map: Mapping[str, str] | None = None,
) -> str:
    """Build the shared warning/live/completed announcement text.

    ``prefix`` carries the milestone's verbatim wording (e.g. ``"Contest
    started"``); this function only supplies the shared chrome around it.

    ``upcoming_start`` is the Eastern start of a contest that has not started;
    ``None`` leaves the start line out.
    """
    detail_lines = []
    if upcoming_start is not None:
        relative_part = f" (⏳ {relative_time})" if relative_time else ""
        detail_lines.append(f"🕒 {_start_text(upcoming_start)}{relative_part}")
    detail_lines.append(_links_line(dk_id, sport_name, sheet_link_url, dashboard_base_url))
    return _assemble(_header(prefix, sport_name, escape_name(contest_name), emoji_map), detail_lines)


def build_live_reply(
    *,
    sport_name: str,
    contest_name: str,
    start_date: str,
    dk_id: int,
    sheet_link_url: str | None = None,
    dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL,
    vip_presence: str | None = None,
) -> str:
    """Build the `!contests` reply; ``vip_presence`` adds a final ``⭐ VIP: ...`` bullet when set."""
    detail_lines = [
        f"🕒 {start_date}",
        *dk_and_links_parts(dk_id, sport_name, sheet_link_url, dashboard_base_url),
    ]
    if vip_presence is not None:
        detail_lines.append(f"⭐ VIP: {vip_presence}")
    return _assemble(_header("Live", sport_name, contest_name), detail_lines)


@dataclass(frozen=True)
class CashedVip:
    """One VIP who cashed: their best entry, plus how much their other cashed entries add."""

    name: str
    rank: int | None
    score: Decimal | None
    margin: Decimal | None
    payout_cents: int
    more_cashed: int = 0
    total_cents: int = 0


@dataclass(frozen=True)
class MissedVip:
    """One VIP who entered and did not cash; ``margin`` is ``None`` when no final score is known."""

    name: str
    margin: Decimal | None


@dataclass(frozen=True)
class SoftFinishSummary:
    """What a soft-finish announcement reports. ``None`` marks a fact the data cannot support."""

    top_score: str
    cashing_score: str
    cashed: tuple[CashedVip, ...] = ()
    cashed_may_be_incomplete: bool = False
    vips_entered: int | None = None
    missed: tuple[MissedVip, ...] = ()
    places_paid: int | None = None
    entries: int | None = None


def _money(cents: int) -> str:
    return f"${cents // 100:,}" if cents % 100 == 0 else f"${cents / 100:,.2f}"


def _cashed_line(vip: CashedVip) -> str:
    # The escaped period stops Discord reading "12." as a list item and renumbering the next ones.
    rank = f"{vip.rank}\\. " if vip.rank is not None else ""
    margin = f" ({vip.margin:+.2f})" if vip.margin is not None else ""
    score = f"{vip.score:.2f}{margin}, " if vip.score is not None else ""
    more = f" (+{vip.more_cashed} more cashed, {_money(vip.total_cents)} total)" if vip.more_cashed else ""
    return f"   {rank}{escape_name(vip.name)}: {score}{_money(vip.payout_cents)}{more}"


def _cashed_part(summary: SoftFinishSummary) -> str:
    title = "⭐ VIPs cashed"
    if summary.vips_entered and not summary.cashed_may_be_incomplete:
        title += f" ({len(summary.cashed)} of {summary.vips_entered})"
    else:
        title += " (visible rows)" if summary.cashed_may_be_incomplete else ""
        title += "" if summary.cashed else ": none"
    return "\n".join([title, *map(_cashed_line, summary.cashed)])


def _missed_part(vip: MissedVip) -> str:
    return escape_name(vip.name) + (f" ({vip.margin:+.2f})" if vip.margin is not None else "")


def _scores_part(summary: SoftFinishSummary) -> str:
    parts = [f"🏆 Top {summary.top_score}", f"💵 Cash line {summary.cashing_score}"]
    if summary.places_paid is not None:
        field = f" of {summary.entries:,}" if summary.entries is not None else ""
        parts.append(f"{summary.places_paid:,}{field} paid")
    return " | ".join(parts)


def build_soft_finish_announcement(
    summary: SoftFinishSummary,
    *,
    sport_name: str,
    contest_name: str,
    dk_id: int,
    is_update: bool = False,
    sheet_link_url: str | None = None,
    dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL,
    emoji_map: Mapping[str, str] | None = None,
) -> str:
    """Build the soft-finish announcement: scores, VIPs who cashed, VIPs who missed, links."""
    prefix = "🏁 Contest soft-finished (updated)" if is_update else "🏁 Contest soft-finished"
    detail_lines = [_scores_part(summary), _cashed_part(summary)]
    if summary.missed:
        detail_lines.append(f"❌ Missed: {', '.join(map(_missed_part, summary.missed))}")
    detail_lines.append(_links_line(dk_id, sport_name, sheet_link_url, dashboard_base_url))
    return _assemble(_header(prefix, sport_name, escape_name(contest_name), emoji_map), detail_lines)


def build_bonus_achievement_announcement(sport_name: str, headline: str) -> str:
    """Build a bonus-achievement announcement: sport emoji + headline, no sheet link/entry fee."""
    return f"{sport_emoji(sport_name)} {sport_name} — {headline}"


def build_double_up_found_announcement(sport_name: str, contests: Sequence[Contest]) -> str | None:
    """Build the double-up-found announcement for one sport's newly found contests.

    Gated: a sport absent from ``DISCORD_ROLE_MAP`` produces no announcement at
    all (``None``), preserving current, intentional scope — not every sport
    gets new-double-up alerts.
    """
    if not contests or sport_name not in DISCORD_ROLE_MAP:
        return None
    emoji, role = DISCORD_ROLE_MAP[sport_name]
    blocks = [
        _assemble(
            f"New double-up found: {sport_emoji(sport_name)} {sport_name} — {escape_name(contest.name)}",
            [
                f"🕒 {contest.start_dt:%Y-%m-%d}",
                f"💰 Entry: {contest.entry_fee} | Entries: {contest.entries}",
                f"🔗 DK: [{contest.id}]({_contest_url(contest.id)})",
            ],
        )
        for contest in contests
    ]
    return f"{emoji} " + "\n\n".join(blocks) + f" {role}"
