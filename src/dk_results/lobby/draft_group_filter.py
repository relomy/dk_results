import datetime
import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any

from dk_results.domain.sport import Sport
from dk_results.lobby.parsing import _parse_start_date, log_draft_group_event
from dk_results.lobby.showdown_overlap import ShowdownGame, overlap_skip_reason

logger = logging.getLogger(__name__)


def _passes_tag(tag: str) -> bool:
    return tag == "Featured"


def get_featured_draft_group_ids(groups: list[dict[str, Any]]) -> set[int]:
    """Return raw draft-group IDs whose tag is exactly ``Featured``."""
    return {group["DraftGroupId"] for group in groups if _passes_tag(group["DraftGroupTag"])}


def _passes_game_type(game_type_id: int, sport: type[Sport]) -> bool:
    if sport.contest_restraint_game_type_id is None:
        return True
    return game_type_id == sport.contest_restraint_game_type_id


def _passes_suffix(suffix: str | None, sport: type[Sport]) -> bool:
    if sport.suffixes is None:
        return True
    if suffix is None:
        return not sport.suffixes or None in sport.suffixes
    return any(pattern.search(suffix) for pattern in sport.get_suffix_patterns())


def _passes_time(dt_start: datetime.datetime, sport: type[Sport]) -> bool:
    if sport.start_windows is None:
        return True
    start = dt_start.time()
    return any(window.contains(start) for window in sport.start_windows)


def _normalize_suffix(suffix: str | None) -> str | None:
    if suffix is None:
        return None
    return suffix.strip() or None


def _skipped_suffix_label(suffix: str | None) -> str:
    return suffix if suffix is not None else "<<none>>"


def _suffix_skip_reason(suffix: str | None) -> str:
    return "suffix required" if suffix is None else "suffix mismatch"


def _log_group_skip(
    sport: type[Sport],
    dt_start: datetime.datetime,
    draft_group_id: int,
    tag: str,
    suffix: str | None,
    contest_type_id: int,
    game_type_id: int,
    reason: str,
) -> None:
    log_draft_group_event(
        "Skip",
        sport,
        dt_start,
        draft_group_id,
        tag,
        suffix,
        contest_type_id,
        game_type_id,
        level=logging.DEBUG,
        reason=reason,
    )


@dataclass
class _DraftGroupAccumulator:
    qualified: list[dict[str, Any]] = field(default_factory=list)
    skipped_suffixes: list[str] = field(default_factory=list)


def _process_draft_group(
    group: dict[str, Any],
    sport: type[Sport],
    acc: _DraftGroupAccumulator,
) -> None:
    tag = group["DraftGroupTag"]
    suffix = _normalize_suffix(group["ContestStartTimeSuffix"])
    draft_group_id = group["DraftGroupId"]
    contest_type_id = group["ContestTypeId"]
    game_type_id = group["GameTypeId"]

    if sport.min_start_gap is None and not _passes_tag(tag):
        if suffix:
            acc.skipped_suffixes.append(suffix)
        return

    dt_start = _parse_start_date(group["StartDateEst"])

    if not _passes_game_type(game_type_id, sport):
        reason = f"game type constraint (!={sport.contest_restraint_game_type_id}, got {game_type_id})"
        _log_group_skip(sport, dt_start, draft_group_id, tag, suffix, contest_type_id, game_type_id, reason)
        return

    if not _passes_suffix(suffix, sport):
        acc.skipped_suffixes.append(_skipped_suffix_label(suffix))
        reason = _suffix_skip_reason(suffix)
        _log_group_skip(sport, dt_start, draft_group_id, tag, suffix, contest_type_id, game_type_id, reason)
        return

    if not _passes_time(dt_start, sport):
        reason = f"start window constraint (not in {sport.start_windows})"
        _log_group_skip(sport, dt_start, draft_group_id, tag, suffix, contest_type_id, game_type_id, reason)
        return

    acc.qualified.append(group)


def _drop_overlapping(
    groups: list[dict[str, Any]],
    sport: type[Sport],
    started: Sequence[ShowdownGame],
    stored_draft_groups: Collection[int],
) -> list[dict[str, Any]]:
    """Drop the groups that lose to an overlapping game; all are kept for a sport without a ``min_start_gap``."""
    if sport.min_start_gap is None:
        return groups
    games = [
        ShowdownGame(
            draft_group_id=group["DraftGroupId"],
            start=_parse_start_date(group["StartDateEst"]).replace(second=0, microsecond=0),
            label=_normalize_suffix(group["ContestStartTimeSuffix"]),
            featured=_passes_tag(group["DraftGroupTag"]),
        )
        for group in groups
    ]
    upcoming_ids = {game.draft_group_id for game in games}
    # A game that starts between the two lobby reads is in both; its upcoming row has the tag.
    all_games = games + [
        game for game in started if game.draft_group_id not in upcoming_ids and _passes_suffix(game.label, sport)
    ]

    kept = []
    for group, game in zip(groups, games, strict=True):
        reason = overlap_skip_reason(game, all_games, sport.min_start_gap, stored_draft_groups)
        if reason is None:
            kept.append(group)
            continue
        _log_group_skip(
            sport,
            game.start,
            game.draft_group_id,
            group["DraftGroupTag"],
            game.label,
            group["ContestTypeId"],
            group["GameTypeId"],
            reason,
        )
    return kept


def filter_draft_groups(
    groups: list[dict[str, Any]],
    sport: type[Sport],
    *,
    started: Sequence[ShowdownGame] = (),
    stored_draft_groups: Collection[int] = frozenset(),
) -> list[int]:
    """Return qualifying draft-group IDs for the given sport.

    ``started`` and ``stored_draft_groups`` matter only to a sport with a ``min_start_gap``:
    the games that have left the upcoming lobby, and the draft groups with a stored contest.
    """
    acc = _DraftGroupAccumulator()

    for group in groups:
        _process_draft_group(group, sport, acc)

    if acc.skipped_suffixes:
        logger.debug("[%4s] Skipped suffixes [%s]", sport.name, ", ".join(acc.skipped_suffixes))

    qualified = _drop_overlapping(acc.qualified, sport, started, stored_draft_groups)
    for group in qualified:
        log_draft_group_event(
            "Append",
            sport,
            _parse_start_date(group["StartDateEst"]),
            group["DraftGroupId"],
            group["DraftGroupTag"],
            _normalize_suffix(group["ContestStartTimeSuffix"]),
            group["ContestTypeId"],
            group["GameTypeId"],
            level=logging.DEBUG,
        )
    return [group["DraftGroupId"] for group in qualified]
