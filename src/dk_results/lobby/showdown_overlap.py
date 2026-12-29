"""Overlapping Showdowns: which single games a sport tracks when their starts are close (ADR-0023)."""

import datetime
import re
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from zoneinfo import ZoneInfo

from dk_results.lobby.parsing import label_or_none

NIGHT_START = datetime.time(18, 0)

_EASTERN = ZoneInfo("America/New_York")
_PARENTHESISED = re.compile(r"\([^()]*\)")


@dataclass(frozen=True)
class ShowdownGame:
    """One Showdown draft group's game. ``start`` is naive ET.

    ``featured`` is ``None`` for a started game: the live lobby has no draft group tags.
    """

    draft_group_id: int
    start: datetime.datetime
    label: str | None
    featured: bool | None

    @property
    def is_night(self) -> bool:
        return self.start.time() >= NIGHT_START

    def __str__(self) -> str:
        return f"{label_or_none(self.label)} dg {self.draft_group_id} at {self.start:%Y-%m-%d %H:%M}"


def started_games(live_contests: Iterable[Mapping[str, Any]], game_type_id: int | None) -> list[ShowdownGame]:
    """The distinct games of ``game_type_id`` among the live lobby's contests.

    The live lobby has no draft groups, so the label comes from the contest name, whose last
    parenthesised part is the draft group's suffix.
    """
    games: dict[int, ShowdownGame] = {}
    for contest in live_contests:
        if contest["gameTypeId"] != game_type_id or contest["dg"] in games:
            continue
        labels = _PARENTHESISED.findall(contest["n"])
        games[contest["dg"]] = ShowdownGame(
            draft_group_id=contest["dg"],
            start=_parse_eastern(contest["sd"]),
            label=labels[-1] if labels else None,
            featured=None,
        )
    return list(games.values())


def _parse_eastern(timestamp: str) -> datetime.datetime:
    """A DraftKings ``/Date(<epoch ms>)/`` as naive ET, whatever the host's time zone."""
    milliseconds = int(re.sub(r"\D", "", timestamp))
    return datetime.datetime.fromtimestamp(milliseconds / 1000, tz=_EASTERN).replace(tzinfo=None)


def overlap_skip_reason(
    game: ShowdownGame,
    games: Iterable[ShowdownGame],
    min_start_gap: datetime.timedelta,
    stored_draft_groups: Collection[int],
) -> str | None:
    """Why ``game`` is skipped, naming the games it overlaps; ``None`` when it is tracked.

    A game overlapping no other is tracked. Among night games that overlap each other, the
    earliest Featured one is. Each game is judged only against the games it overlaps itself.
    """
    rivals = [
        other
        for other in games
        if other.draft_group_id != game.draft_group_id and abs(other.start - game.start) < min_start_gap
    ]
    if not rivals:
        return None
    if game.is_night and all(rival.is_night for rival in rivals):
        return _night_skip_reason(game, rivals, stored_draft_groups)
    return _overlap_reason(rivals)


def _night_skip_reason(
    game: ShowdownGame, rivals: list[ShowdownGame], stored_draft_groups: Collection[int]
) -> str | None:
    """Why night ``game`` loses to the night games it overlaps; ``None`` when it is the one kept."""
    if not game.featured:
        return f"{_overlap_reason(rivals)}; not Featured"

    winners = [rival for rival in rivals if rival.featured and rival.start <= game.start]
    if winners:
        return f"{_overlap_reason(winners)}; Featured and not later"
    return _tracked_before_start_reason(game, rivals, stored_draft_groups)


def _tracked_before_start_reason(
    game: ShowdownGame, rivals: list[ShowdownGame], stored_draft_groups: Collection[int]
) -> str | None:
    """Why Featured night ``game`` loses to a started game; ``None`` when no started game was tracked instead."""
    if game.draft_group_id in stored_draft_groups:
        return None
    # A started game's tag is unknown, but only a tracked game has a stored contest.
    tracked = [rival for rival in rivals if rival.featured is None and rival.draft_group_id in stored_draft_groups]
    if tracked:
        return f"{_overlap_reason(tracked)}; started and already tracked"
    return None


def _overlap_reason(rivals: Iterable[ShowdownGame]) -> str:
    return "overlaps " + ", ".join(str(rival) for rival in rivals)
