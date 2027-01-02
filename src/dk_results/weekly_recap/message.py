"""The recap as a Discord Components V2 message: fixed sentences, rotated by week number."""

from __future__ import annotations

import re
from collections.abc import Callable
from fractions import Fraction
from typing import Any

from dk_results.discord_announcements.chrome import escape_name

from .awards import Award, Kind, Recap
from .results import Result
from .week import RecapWeek

MAX_NAMES_LENGTH = 150
"""A longer list of names is shortened to a head count, so the post stays within Discord's limits."""
FOOTER = "Only contests with saved standings are counted."

_ACCENT = 0x5865F2
_CONTAINER = 17
_TEXT = 10
_MATCHUP = re.compile(r"\(([A-Z0-9]{2,4} (?:@|vs\.?) [A-Z0-9]{2,4})\)")
_SPORT_NAMES = {
    "GOLF": "Golf",
    "NAS": "NASCAR",
    "NBAShowdown": "NBA Showdown",
    "NFLAfternoon": "NFL Afternoon",
    "NFLEarly": "NFL Early",
    "NFLShowdown": "NFL Showdown",
    "SOC": "Soccer",
    "TEN": "Tennis",
}

_HEADINGS = {
    Kind.BEST_LINEUP: "💎 Best lineup",
    Kind.MOST_COPIED: "👯 Most copied",
    Kind.SWEATIEST_CASH: "😮‍💨 Sweatiest cash",
    Kind.CLOSEST_MISS: "💔 Closest miss",
    Kind.LONE_WOLF: "🐺 Lone wolf",
    Kind.CASHED: "🫠 “Cashed”",
}

_SENTENCES = {
    Kind.BEST_LINEUP: (
        "{who}, {contest}: **{place}**.{captain} Nobody outside the crew had it.",
        "An original from {who}: **{place}** in {contest}.{captain} No one else played it.",
        "In {contest}, {who} finished **{place}** with a lineup nobody else had.{captain}",
    ),
    Kind.MOST_COPIED: (
        "{who}, {contest}: **{others} others** played that exact lineup. Finished {place}, got back {back}.",
        (
            "Great minds? In {contest}, {who} shared a lineup with **{others} others** and finished {place}."
            " Got back {back}."
        ),
        "{who} had company in {contest}: **{others}** identical lineups. Finished {place}, got back {back}.",
    ),
    Kind.SWEATIEST_CASH: (
        "{who}, {contest}: only **{margin}** ahead of the best score that got nothing. Got back {back}.",
        "Too close. {who} cleared the unpaid pack in {contest} by **{margin}** and got back {back}.",
        "{who} survived {contest} with **{margin}** to spare. Got back {back}.",
    ),
    Kind.CLOSEST_MISS: (
        "{who}, {contest}: **{margin}** short of a cash.",
        "So near: {who} missed the money in {contest} by **{margin}**.",
        "{who} needed **{margin}** more in {contest}.",
    ),
    Kind.CASHED: (
        "{who}, {contest}: finished in the money and got back {back}.",
        "Technically a cash. {who} got back {back} in {contest}.",
        "{who} “cashed” {contest}: {back} came home.",
    ),
}

_LONE_WON = (
    "{who} left the pack in {contest} and got back {back}. {group} got back {group_back}.{player}",
    "Going solo paid: {who} got back {back} in {contest}. {group} got back {group_back}.{player}",
    "{contest}: {who} broke ranks. Got back {back}; {group} got back {group_back}.{player}",
)
_LONE_LOST = (
    _LONE_WON[0],
    "Should have copied: {who} got back {back} in {contest}. {group} got back {group_back}.{player}",
    _LONE_WON[2],
)


def _names(friends: tuple[str, ...]) -> str:
    names = [escape_name(name) for name in friends]
    joined = names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"
    if len(names) > 1 and len(joined) > MAX_NAMES_LENGTH:
        return f"{len(names)} of the crew"
    return joined


def _contest_label(result: Result) -> str:
    info = result.contest
    matchup = _MATCHUP.search(info.name)
    sport = _SPORT_NAMES.get(info.sport.name, info.sport.name)
    return f"{escape_name(matchup[1]) if matchup else sport} ({info.start:%a})"


def _ordinal(number: int) -> str:
    suffix = "th" if 10 <= number % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number:,}{suffix}"


def _place(result: Result) -> str:
    tied = "tied " if result.tied > 1 else ""
    return f"{tied}{_ordinal(result.rank)} of {result.field_size:,}"


def _decimal(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _percent(returned: Fraction) -> str:
    """A return below the entry, never rounded to nothing or to the whole of it."""
    if returned < Fraction(1, 100):
        return "under 1%"
    percent = round(returned * 100)
    return "just under 100%" if percent > 99 else f"{percent}%"


def _back(returned: Fraction) -> str:
    """What came back: a share of the entry when it lost money, otherwise a multiple of it."""
    if not returned:
        return "nothing"
    if returned < 1:
        return f"{_percent(returned)} of the entry"
    if returned == 2:
        return "double"
    text = f"{float(returned):.2f}x"
    return "just over 1x" if text == "1.00x" and returned != 1 else text


def _player(award: Award) -> str:
    """Lone wolf's last sentence: the player who made the difference."""
    player = award.player
    if player is None:
        return ""
    points = "" if player.points is None else f" ({_decimal(player.points)} pts)"
    lead = "The difference" if award.result.ahead or player.captain else "Left out"
    role = " at captain" if player.captain else ""
    return f" {lead}: {escape_name(player.name)}{role}{points}."


def _sentence(award: Award, pick: Callable[[tuple[str, ...]], str]) -> str:
    result = award.result
    values = {
        "who": _names(result.friends),
        "contest": _contest_label(result),
        "place": _place(result),
        "back": _back(result.returned),
        "others": result.others,
        "captain": f" {escape_name(result.captain)} at captain." if result.captain else "",
        "margin": "" if award.margin is None else _decimal(award.margin),
    }
    if award.group is None:
        return pick(_SENTENCES[award.kind]).format(**values)

    templates = _LONE_WON if result.ahead else _LONE_LOST
    values |= {"group": _names(award.group.friends), "group_back": _back(award.group.returned)}
    return pick(templates).format(player=_player(award), **values)


def _dates(week: RecapWeek) -> str:
    start, end = week.starting, week.ending
    return f"{start:%b} {start.day} \u2013 {end:%b} {end.day}"


def _top_line(recap: Recap, week: RecapWeek) -> str:
    if recap.ahead == recap.cashed == 1:
        ahead = "It"
    elif not recap.ahead:
        ahead = "None"
    elif recap.ahead < recap.cashed:
        ahead = f"Only **{recap.ahead}**"
    else:
        ahead = f"All **{recap.ahead}**"
    return (
        f"📋 **{_dates(week)}:** The crew cashed **{recap.cashed} of {recap.entries}**. "
        f"{ahead} got back more than the entry."
    )


def _text(content: str) -> dict[str, Any]:
    return {"type": _TEXT, "content": content}


def render(recap: Recap, week: RecapWeek) -> list[dict[str, Any]]:
    """The message's components: the top line, then a box with the title, one block per award and the footer."""
    number = week.ending.isocalendar().week

    def pick(options: tuple[str, ...]) -> str:
        return options[number % len(options)]

    blocks = [_text(f"## 🏆 Week awards · {_dates(week)}")]
    blocks += [_text(f"**{_HEADINGS[a.kind]}**\n{_sentence(a, pick)}") for a in recap.awards]
    blocks.append(_text(f"-# {FOOTER}"))
    return [_text(_top_line(recap, week)), {"type": _CONTAINER, "accent_color": _ACCENT, "components": blocks}]


def plain_text(components: list[dict[str, Any]]) -> str:
    """The message's words in order, for a dry run."""
    return "\n\n".join(
        component["content"] if component["type"] == _TEXT else plain_text(component["components"])
        for component in components
    )
