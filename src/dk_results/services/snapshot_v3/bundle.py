"""The typed source bundle: everything the Snapshot collector hands to build."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from dk_results.services.snapshot_v3.normalize import completed_at_field, live_cut_field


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
    # golf
    live_cut: Mapping[str, Any] | None = None


def _dollars(cents: int | None) -> float | None:
    return None if cents is None else cents / 100


def _rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def _legacy_contest(bundle: SourceBundle) -> dict[str, Any]:
    return {
        "contest_id": bundle.contest_id,
        "name": bundle.name,
        "sport": bundle.sport,
        "contest_type": "classic",
        "currency": "USD",
        "start_time_utc": bundle.start_time,
        "state": bundle.state,
        **completed_at_field(bundle.completed_at),
        "entry_fee": _dollars(bundle.entry_fee_cents),
        "prize_pool": _dollars(bundle.prize_pool_cents),
        "entries": bundle.max_entries,
        "max_entries": bundle.max_entries,
        "max_entries_per_user": bundle.max_entries_per_user,
        "positions_paid": bundle.positions_paid,
    }


def _legacy_ownership(bundle: SourceBundle) -> dict[str, Any]:
    return {
        "ownership_remaining_total_pct": bundle.field_remaining_pct,
        "field_remaining_pct": bundle.field_remaining_pct,
        "field_remaining_is_partial": bundle.field_remaining_is_partial,
        "vip_remaining_by_entry_key": dict(bundle.vip_remaining_by_entry_key),
        "vip_remaining_is_partial_by_entry_key": dict(bundle.vip_remaining_is_partial_by_entry_key),
        "avg_salary_per_player_remaining": bundle.avg_salary_per_player_remaining,
        "non_cashing_user_count": bundle.non_cashing_user_count,
        "non_cashing_avg_pmr": bundle.non_cashing_avg_pmr,
        "watchlist_entries": _rows(bundle.watchlist_entries),
        "top_remaining_players": _rows(bundle.top_remaining_players),
    }


def to_legacy_dict(bundle: SourceBundle) -> dict[str, Any]:
    """The dict bundle that derive and the builder still read.

    Temporary (relomy/dk_results#345): delete it once they read ``SourceBundle`` (relomy/dk_results#341).
    """
    return {
        "sport": bundle.sport,
        "contest": _legacy_contest(bundle),
        "selected_contest_id": bundle.contest_id,
        "selection_reason": dict(bundle.selection_reason),
        "cash_line": {"cutoff_type": "positions_paid", "rank": bundle.cash_rank, "points": bundle.cash_points},
        "players": _rows(bundle.players),
        "standings": _rows(bundle.standings),
        "vip_lineups": _rows(bundle.vip_lineups),
        "train_clusters": _rows(bundle.train_clusters),
        "ownership": _legacy_ownership(bundle),
        **live_cut_field(None if bundle.live_cut is None else dict(bundle.live_cut)),
    }
