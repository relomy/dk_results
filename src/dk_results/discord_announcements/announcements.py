"""The pushed announcements: one ``build_*`` function per kind, each returning plain message text.

The kinds are contest-warning, live, completed, soft-finish, replay GIF, bonus-achievement and double-up-found.
Each builder accepts only the fields relevant to its kind; there is no shared schema forcing empty
placeholders.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dk_results.discord_announcements.chrome import (
    DEFAULT_DASHBOARD_BASE_URL,
    _contest_url,
    _links,
    _start_text,
    dashboard_link,
    escape_name,
    replay_link,
    sport_emoji,
)

if TYPE_CHECKING:
    from decimal import Decimal

    from dk_results.domain.contest import Contest

# Sport -> (emoji, role mention). Also doubles as the double-up-found
# announcement's eligibility gate: a sport absent from this map gets no
# double-up announcement at all. Intentional, existing behavior.
DISCORD_ROLE_MAP: dict[str, tuple[str, str]] = {
    "NBA": (":basketball:", "<@&1034206287153594470>"),
    "CFB": (":football:", "<@&1034214536544268439>"),
    "GOLF": (":golf:", "<@&1040014001452630046>"),
    "NFLShowdown": ("<:stonks:858081117876518964>", "<@&1312478274085191770>"),
}


SOFT_FINISHED_PREFIX = "⏳ Contest soft-finished"
CONTEST_ENDED_PREFIX = "🏁 Contest ended"
# Discord's limit on one message's characters.
MESSAGE_LIMIT = 2000


def _header(prefix: str, sport_name: str, contest_name: str, emoji_map: Mapping[str, str] | None = None) -> str:
    return f"{prefix}: {sport_emoji(sport_name, emoji_map)} {sport_name} — {contest_name}"


def _assemble(header: str, detail_lines: Sequence[str]) -> str:
    return "\n".join([header, *(f"• {line}" for line in detail_lines)])


def _links_line(
    dk_id: int,
    sport_name: str,
    sheet_link_url: str | None,
    dashboard_base_url: str | None,
    replay_url: str | None = None,
) -> str:
    """The pushed milestones' last line: short labels, leaving out a link that is not configured."""
    return _links(
        ("🔗", "DK", _contest_url(dk_id)),
        ("🎞️", "Replay", replay_url),
        ("📈", "Dashboard", dashboard_link(sport_name, dashboard_base_url)),
        ("📊", "Sheet", sheet_link_url),
    )


def _vip_lines(names: Sequence[str], complete: bool) -> list[str]:
    """The line naming the VIPs entered, or none."""
    if not names:
        return []
    label = "VIPs in" if complete else "VIPs in at least"
    return [f"👥 {label}: {', '.join(escape_name(name) for name in names)}"]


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
    vip_names: Sequence[str] = (),
    vips_complete: bool = True,
) -> str:
    """Build the shared warning/live/completed announcement text.

    ``prefix`` carries the milestone's verbatim wording (e.g. ``"Contest
    started"``); this function only supplies the shared chrome around it.

    ``upcoming_start`` is the Eastern start of a contest that has not started;
    ``None`` leaves the start line out. ``vip_names`` adds a line naming them, worded "at least"
    when ``vips_complete`` is false.
    """
    detail_lines = []
    if upcoming_start is not None:
        relative_part = f" (⏳ {relative_time})" if relative_time else ""
        detail_lines.append(f"🕒 {_start_text(upcoming_start)}{relative_part}")
    detail_lines.extend(_vip_lines(vip_names, vips_complete))
    detail_lines.append(_links_line(dk_id, sport_name, sheet_link_url, dashboard_base_url))
    return _assemble(_header(prefix, sport_name, escape_name(contest_name), emoji_map), detail_lines)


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


def _with_replay(message: Callable[[str | None], str], replay_url: str | None) -> str:
    """``message`` with the replay link, unless it only fits one Discord message without it."""
    linked = message(replay_url)
    # Split in two, a results message could be neither edited nor replaced.
    return linked if len(linked) <= MESSAGE_LIMIT else message(None)


def build_soft_finish_announcement(
    summary: SoftFinishSummary,
    *,
    sport_name: str,
    contest_name: str,
    dk_id: int,
    is_update: bool = False,
    ended: bool = False,
    has_replay: bool = False,
    sheet_link_url: str | None = None,
    dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL,
    emoji_map: Mapping[str, str] | None = None,
) -> str:
    """Build the soft-finish announcement: scores, VIPs who cashed, VIPs who missed, links.

    ``ended`` heads the same layout as the finished contest's results. ``has_replay`` adds the replay link,
    where it fits.
    """
    prefix = f"{SOFT_FINISHED_PREFIX} (updated)" if is_update else SOFT_FINISHED_PREFIX
    if ended:
        prefix = CONTEST_ENDED_PREFIX
    detail_lines = [_scores_part(summary), _cashed_part(summary)]
    if summary.missed:
        detail_lines.append(f"❌ Missed: {', '.join(map(_missed_part, summary.missed))}")
    header = _header(prefix, sport_name, escape_name(contest_name), emoji_map)

    def message(replay_url: str | None) -> str:
        links = _links_line(dk_id, sport_name, sheet_link_url, dashboard_base_url, replay_url)
        return _assemble(header, [*detail_lines, links])

    return _with_replay(message, replay_link(dk_id, dashboard_base_url) if has_replay else None)


def mark_ended(soft_finish: str) -> str:
    """A sent soft-finish announcement with only its heading changed to "Contest ended"."""
    header, newline, details = soft_finish.partition("\n")
    return f"{CONTEST_ENDED_PREFIX}: {header.partition(': ')[2]}{newline}{details}"


def build_replay_gif_announcement(
    *,
    sport_name: str,
    contest_name: str,
    dk_id: int,
    dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL,
    emoji_map: Mapping[str, str] | None = None,
) -> str:
    """Build the short text that goes with a contest's replay GIF."""
    links = _links(
        ("🔗", "DK", _contest_url(dk_id)),
        ("📈", "Replay", replay_link(dk_id, dashboard_base_url)),
    )
    return _assemble(_header("🎞️ Contest replay", sport_name, escape_name(contest_name), emoji_map), [links])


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
