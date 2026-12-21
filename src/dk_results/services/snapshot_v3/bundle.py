"""The typed source bundle: everything the Snapshot collector hands to build."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from dk_results.domain.draftables import Game


def _empty_mapping() -> Mapping[str, Any]:
    return MappingProxyType({})


@dataclass(frozen=True, kw_only=True)
class SourceBundle:
    """One contest's collected facts, each under one name and in published units (cents, UTC).

    Contest identity has no defaults; every optional section defaults to empty. Rows are the published
    row shapes, and the scalars the sources return as mixed types stay ``Any`` (ADR-0006).
    """

    # contest identity
    sport: str  # lowercase, as published
    draftkings_sport: str  # the sport class's DraftKings sport; GOLF for every golf contest kind
    contest_id: str
    name: Any
    state: str | None  # live, completed, cancelled, upcoming, or None when unknown
    start_time: str | None  # UTC
    entry_fee_cents: int | None
    prize_pool_cents: int | None
    max_entries: Any
    max_entries_per_user: Any
    selection_reason: Mapping[str, Any]
    # contest facts the payload leaves out when unknown
    completed_at: str | None = None  # UTC; only a completed contest carries it
    positions_paid: int | None = None
    # cash line
    cash_rank: int | None = None
    cash_points: float | None = None
    # rows
    players: Sequence[dict[str, Any]] = ()
    standings: Sequence[dict[str, Any]] = ()
    vip_lineups: Sequence[dict[str, Any]] = ()
    train_clusters: Sequence[dict[str, Any]] = ()
    watchlist_entries: Sequence[dict[str, Any]] = ()
    top_remaining_players: Sequence[dict[str, Any]] = ()  # the non-cashing entries' players
    # remaining and non-cashing metrics
    field_remaining_pct: float | None = None
    field_remaining_is_partial: bool = False
    vip_remaining_by_entry_key: Mapping[str, float] = field(default_factory=_empty_mapping)
    vip_remaining_is_partial_by_entry_key: Mapping[str, bool] = field(default_factory=_empty_mapping)
    avg_salary_per_player_remaining: float | None = None
    non_cashing_user_count: int | None = None
    non_cashing_avg_pmr: float | None = None
    # games from draftables, ordered by start time then competition ID; empty when unread
    games: Sequence[Game] = ()
    # golf
    live_cut: Mapping[str, Any] | None = None
