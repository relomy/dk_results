import datetime
import logging
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from dk_results.domain.sport import Sport
from dk_results.lobby.parsing import _parse_start_date, label_or_none, log_draft_group_event
from dk_results.lobby.showdown_overlap import ShowdownGame, overlap_skip_reason

if TYPE_CHECKING:
    from dk_results.persistence.contestdatabase import ContestDatabase

logger = logging.getLogger(__name__)


def _passes_tag(tag: str) -> bool:
    return tag == "Featured"


def get_featured_draft_group_ids(groups: list[dict[str, Any]]) -> set[int]:
    """Return raw draft-group IDs whose tag is exactly ``Featured``."""
    return {group["DraftGroupId"] for group in groups if _passes_tag(group["DraftGroupTag"])}


def _passes_tag_for_sport(tag: str, sport: type[Sport]) -> bool:
    """A sport with an overlap rule, or one that does not require the tag, passes any tag."""
    if sport.min_start_gap is not None or not sport.requires_featured_tag:
        return True
    return _passes_tag(tag)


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


def _suffix_skip_reason(suffix: str | None) -> str:
    return "suffix required" if suffix is None else "suffix mismatch"


@dataclass(frozen=True)
class SkippedDraftGroup:
    """A draft group a sport does not track, and why."""

    draft_group_id: int
    start: datetime.datetime | None
    label: str | None
    reason: str

    def __str__(self) -> str:
        start = f"{self.start:%Y-%m-%d %H:%M}" if self.start else "<<no start>>"
        return f"dg {self.draft_group_id} {label_or_none(self.label)} {start}: {self.reason}"


@dataclass(frozen=True)
class DraftGroupSelection:
    """The draft groups a sport tracks (``eligible``, in lobby order) and those it skips."""

    eligible: list[int]
    skipped: list[SkippedDraftGroup]


def _skipped(group: dict[str, Any], reason: str, start: datetime.datetime | None) -> SkippedDraftGroup:
    return SkippedDraftGroup(group["DraftGroupId"], start, _normalize_suffix(group["ContestStartTimeSuffix"]), reason)


def _start_or_none(group: dict[str, Any]) -> datetime.datetime | None:
    """A group's start, or ``None`` when it can't be read; a group skipped for its tag was never parsed."""
    try:
        return _parse_start_date(group["StartDateEst"])
    except (KeyError, TypeError, ValueError):
        return None


def _record_skip(
    sport: type[Sport], group: dict[str, Any], dt_start: datetime.datetime, reason: str
) -> SkippedDraftGroup:
    """Build the skip, log it at debug level and return it."""
    skip = _skipped(group, reason, dt_start)
    log_draft_group_event(
        "Skip",
        sport,
        dt_start,
        group["DraftGroupId"],
        group["DraftGroupTag"],
        skip.label,
        group["ContestTypeId"],
        group["GameTypeId"],
        level=logging.DEBUG,
        reason=reason,
    )
    return skip


@dataclass
class _DraftGroupAccumulator:
    qualified: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[SkippedDraftGroup] = field(default_factory=list)
    skipped_suffixes: list[str] = field(default_factory=list)


def _process_draft_group(
    group: dict[str, Any],
    sport: type[Sport],
    acc: _DraftGroupAccumulator,
) -> None:
    tag = group["DraftGroupTag"]
    suffix = _normalize_suffix(group["ContestStartTimeSuffix"])
    game_type_id = group["GameTypeId"]

    if not _passes_tag_for_sport(tag, sport):
        if suffix:
            acc.skipped_suffixes.append(suffix)
        acc.skipped.append(_skipped(group, f"tag {label_or_none(tag)} is not Featured", _start_or_none(group)))
        return

    dt_start = _parse_start_date(group["StartDateEst"])

    if not _passes_game_type(game_type_id, sport):
        reason = f"game type constraint (!={sport.contest_restraint_game_type_id}, got {game_type_id})"
        acc.skipped.append(_record_skip(sport, group, dt_start, reason))
        return

    if not _passes_suffix(suffix, sport):
        acc.skipped_suffixes.append(label_or_none(suffix))
        acc.skipped.append(_record_skip(sport, group, dt_start, _suffix_skip_reason(suffix)))
        return

    if not _passes_time(dt_start, sport):
        reason = f"start window constraint (not in {sport.start_windows})"
        acc.skipped.append(_record_skip(sport, group, dt_start, reason))
        return

    acc.qualified.append(group)


def _drop_overlapping(
    groups: list[dict[str, Any]],
    sport: type[Sport],
    started: Sequence[ShowdownGame],
    stored_draft_groups: Collection[int],
) -> tuple[list[dict[str, Any]], list[SkippedDraftGroup]]:
    """Split the groups into those kept and those that lose to an overlapping game.

    All are kept for a sport without a ``min_start_gap``.
    """
    if sport.min_start_gap is None:
        return groups, []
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
    skipped = []
    for group, game in zip(groups, games, strict=True):
        reason = overlap_skip_reason(game, all_games, sport.min_start_gap, stored_draft_groups)
        if reason is None:
            kept.append(group)
            continue
        skipped.append(_record_skip(sport, group, game.start, reason))
    return kept, skipped


def needs_stored_draft_groups(sport: type[Sport]) -> bool:
    """Whether the overlap or fallback rules of ``sport`` look at its stored draft groups (ADR-0023)."""
    return sport.min_start_gap is not None or sport.dub_fallback_min_entries is not None


def load_stored_draft_groups(sport: type[Sport], db: "ContestDatabase") -> set[int]:
    """The draft groups the overlap and fallback rules treat as already tracked; empty for other sports."""
    if not needs_stored_draft_groups(sport):
        return set()
    return db.get_stored_draft_groups(sport.name)


def select_draft_groups(
    groups: list[dict[str, Any]],
    sport: type[Sport],
    *,
    started: Sequence[ShowdownGame] = (),
    stored_draft_groups: Collection[int] = frozenset(),
) -> DraftGroupSelection:
    """Decide which draft groups ``sport`` tracks, with a reason for each one it skips.

    The one answer to "which games would we track" for the scheduled job and ``dkcontests
    --sport-class`` alike. ``started`` and ``stored_draft_groups`` matter only to a sport with a
    ``min_start_gap``: the games that have left the upcoming lobby, and the draft groups with a
    stored contest (ADR-0023).
    """
    acc = _DraftGroupAccumulator()

    for group in groups:
        _process_draft_group(group, sport, acc)

    if acc.skipped_suffixes:
        logger.debug("[%4s] Skipped suffixes [%s]", sport.name, ", ".join(acc.skipped_suffixes))

    qualified, overlapped = _drop_overlapping(acc.qualified, sport, started, stored_draft_groups)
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
    return DraftGroupSelection([group["DraftGroupId"] for group in qualified], [*acc.skipped, *overlapped])
