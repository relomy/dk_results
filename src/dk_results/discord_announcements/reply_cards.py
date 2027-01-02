"""The bot's `!upcoming`, `!live` and `!contests` replies, laid out as :class:`Card` values.

``bot/discord_bot.py`` turns those into embeds, so the scheduled jobs that import this package do not
load ``discord.py``.
"""

from __future__ import annotations

import datetime
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from dk_results.discord_announcements.chrome import (
    DEFAULT_DASHBOARD_BASE_URL,
    _break_mentions,
    _clock_text,
    _contest_url,
    _links,
    _start_text,
    dashboard_link,
    escape_name,
    sport_emoji,
)

if TYPE_CHECKING:
    from dk_results.persistence.contestdatabase import StandingsCashSnapshot, VipCashStatus

UPCOMING_COLOUR = 0x3498DB
LIVE_COLOUR = 0x2ECC71

# Discord allows 4096 characters per embed description, but may count an emoji as two.
_MAX_CARD_TEXT = 4000

# Square brackets that Discord keeps as text inside a link: balanced, not nested, and not a link themselves.
_LINK_SAFE_BRACKETS_RE = re.compile(r"[^\[\]]*(\[[^\[\]]*\](?!\()[^\[\]]*)*")


@dataclass(frozen=True)
class Card:
    """One embed of a bot reply, sent as its own message."""

    title: str
    text: str
    colour: int


@dataclass(frozen=True)
class UpcomingContest:
    """One upcoming contest; ``start`` is Eastern. A sport has one for each slate listed.

    ``qualifies`` is false when it misses the sport's criteria and no VIP is saved for it. ``vips_as_of``
    is when ``vip_names`` were read (Eastern); ``vips_complete`` is false when they may be only some.
    """

    sport_name: str
    contest_name: str
    dk_id: int
    start: datetime.datetime
    qualifies: bool = True
    vip_names: tuple[str, ...] = ()
    vips_as_of: datetime.datetime | None = None
    vips_complete: bool = True


@dataclass(frozen=True)
class LiveContest:
    """What one live contest's block reports; ``None`` marks an unknown fact, which is left out.

    ``start`` is Eastern. ``vip_entered`` shows only while no VIP row is stored.
    """

    sport_name: str
    contest_name: str
    dk_id: int
    start: datetime.datetime | None
    snapshot: StandingsCashSnapshot
    places_paid: int | None = None
    vip_entered: bool | None = None
    sheet_link_url: str | None = None


def _pages(sections: Sequence[tuple[str, Sequence[str], str]]) -> list[str]:
    """Join ``(heading, items, item separator)`` sections into as few card texts as fit.

    A blank line separates sections. A section that is split repeats its heading.
    """
    pages: list[str] = []
    for heading, items, separator in sections:
        for index, item in enumerate(items):
            headed = f"{heading}\n{item}" if heading else item
            joined = pages[-1] + (f"{separator}{item}" if index else f"\n\n{headed}") if pages else headed
            if pages and len(joined) <= _MAX_CARD_TEXT:
                pages[-1] = joined
            else:
                pages.append(headed)
    return pages


def _cards(title: str, pages: Sequence[str], colour: int) -> list[Card]:
    return [Card(f"{title} (continued)" if index else title, page, colour) for index, page in enumerate(pages)]


def _bare(url: str | None) -> str | None:
    """A link target without the ``<>`` that stops previews in plain messages; an embed has none to stop."""
    return url.strip("<>") if url else None


def _contest_link(contest_name: str, dk_id: int) -> str:
    """The contest name as its DraftKings link.

    Not ``escape_name``: Discord shows a backslash inside link text literally. Square brackets that
    could break the link become round ones.
    """
    text = _break_mentions(contest_name)
    if not _LINK_SAFE_BRACKETS_RE.fullmatch(text):
        text = text.replace("[", "(").replace("]", ")")
    return f"[{text}]({_bare(_contest_url(dk_id))})"


def _relative_timestamp(moment: datetime.datetime) -> str:
    """Discord's own "in 10 hours" / "an hour ago", which stays correct when read later."""
    return f"<t:{int(moment.timestamp())}:R>"


def _day_heading(day: datetime.date, today: datetime.date) -> str:
    prefix = {0: "Today, ", 1: "Tomorrow, "}.get((day - today).days, "")
    return f"**{prefix}{day:%a %b} {day.day}**"


def _sport_line(sport_name: str, start: datetime.datetime | None) -> str:
    when = f" · {_clock_text(start)} · {_relative_timestamp(start)}" if start is not None else ""
    return f"{sport_emoji(sport_name)} **{sport_name}**{when}"


def _saved_vip_lines(contest: UpcomingContest) -> list[str]:
    """The VIPs saved for the contest and how old the read is, or no line."""
    if not contest.vip_names or contest.vips_as_of is None:
        return []
    prefix = "" if contest.vips_complete else "at least: "
    names = ", ".join(escape_name(name) for name in contest.vip_names)
    return [f"👥 {prefix}{names} (as of {_clock_text(contest.vips_as_of).removesuffix(' ET')})"]


def _upcoming_item(contest: UpcomingContest) -> str:
    return "\n".join(
        [
            _sport_line(contest.sport_name, contest.start),
            _contest_link(contest.contest_name, contest.dk_id),
            *_saved_vip_lines(contest),
        ]
    )


def _unqualified_item(contest: UpcomingContest) -> str:
    return (
        f"-# {sport_emoji(contest.sport_name)} {contest.sport_name} · {_start_text(contest.start)}"
        f" · {_contest_link(contest.contest_name, contest.dk_id)}"
    )


def build_upcoming_cards(contests: Sequence[UpcomingContest], today: datetime.date) -> list[Card]:
    """Build the `!upcoming` reply; ``today`` is the Eastern date. More than one card only when one is full."""
    ordered = sorted(contests, key=lambda contest: contest.start)
    days: dict[datetime.date, list[str]] = {}
    for contest in ordered:
        if contest.qualifies:
            days.setdefault(contest.start.date(), []).append(_upcoming_item(contest))
    sections = [(_day_heading(day, today), items, "\n\n") for day, items in days.items()]
    unqualified = [_unqualified_item(contest) for contest in ordered if not contest.qualifies]
    sections.append(("**Below the usual minimum**\n-# Next one listed for each sport:", unqualified, "\n"))
    return _cards("Upcoming contests", _pages(sections), UPCOMING_COLOUR)


def _no_points_yet(snapshot: StandingsCashSnapshot) -> bool:
    """Whether the cash line and every VIP are still at 0, where all entries tie and look paid."""
    return snapshot.cash_line[1] == 0 and not any(vip.points for vip in snapshot.vip_statuses)


def _shown_cash_points(snapshot: StandingsCashSnapshot) -> float | None:
    return None if _no_points_yet(snapshot) else snapshot.cash_line[1]


def _cash_line(contest: LiveContest) -> list[str]:
    """The cash line, places paid and, while no VIP row is stored, VIP presence: one line, or none."""
    cash_points = _shown_cash_points(contest.snapshot)
    parts = [f"Cash line **{cash_points:.2f}**"] if cash_points is not None else []
    if contest.places_paid:
        parts.append(f"{'top' if parts else 'Top'} {contest.places_paid:,} paid")
    if parts:
        parts[0] = f"💵 {parts[0]}"
    if contest.vip_entered is not None and not contest.snapshot.vip_statuses:
        parts.append("⭐ VIP entered, no scores yet" if contest.vip_entered else "⭐ No VIP entered")
    return [" · ".join(parts)] if parts else []


def _live_vip_line(vip: VipCashStatus, cash_rank: int | None, cash_points: float | None) -> str:
    cashing = cash_rank is not None and vip.rank is not None and vip.rank <= cash_rank
    parts = [f"{'🤑' if cashing else '☠️'} **{escape_name(vip.vip_name)}**"]
    if vip.points is not None:
        margin = f" ({vip.points - cash_points:+.2f})".replace("-", "\u2212") if cash_points is not None else ""
        parts.append(f"{vip.points:.2f}{margin}")
    if vip.rank is not None:
        parts.append(f"rank {vip.rank:,}")
    return " · ".join(parts)


def _vip_lines(snapshot: StandingsCashSnapshot) -> list[str]:
    if snapshot.vip_statuses and _no_points_yet(snapshot):
        names = ", ".join(f"**{escape_name(vip.vip_name)}**" for vip in snapshot.vip_statuses)
        return [f"⭐ {names} entered, no scores yet"]
    return [_live_vip_line(vip, *snapshot.cash_line) for vip in snapshot.vip_statuses]


def _live_lines(contest: LiveContest, dashboard_base_url: str | None) -> list[str]:
    """A live contest's lines below its sport line."""
    links = _links(
        ("📈", "Dashboard", _bare(dashboard_link(contest.sport_name, dashboard_base_url))),
        ("📊", "Sheet", _bare(contest.sheet_link_url)),
    )
    return [
        _contest_link(contest.contest_name, contest.dk_id),
        *_cash_line(contest),
        *_vip_lines(contest.snapshot),
        *([links] if links else []),
    ]


def build_live_cards(
    contests: Sequence[LiveContest], dashboard_base_url: str | None = DEFAULT_DASHBOARD_BASE_URL
) -> list[Card]:
    """Build the `!live` and `!contests` reply. More than one card only when one is full.

    Cards split between contests; a contest too long for one card is split between its lines.
    """
    blocks = [
        block
        for contest in contests
        for block in _pages(
            [(_sport_line(contest.sport_name, contest.start), _live_lines(contest, dashboard_base_url), "\n")]
        )
    ]
    return _cards("Live contests", _pages([("", blocks, "\n\n")]), LIVE_COLOUR)
