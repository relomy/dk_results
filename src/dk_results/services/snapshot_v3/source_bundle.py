"""The collector's assembly step: typed collection results to a ``SourceBundle``.

The only place that knows source field names and units. Ownership remaining, field remaining and VIP
remaining over the full standings, standings truncation, Live golf and VIP normalization happen here.
Nothing here reads a source, apart from the Live golf one it is handed.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from dk_results.analytics.contest_metrics import average_remaining_salary
from dk_results.analytics.game_status import is_locked_slot
from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.sport import Sport
from dk_results.services.snapshot_v3 import sections
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.contest_selection import (
    _build_selection_reason,
    _completed_at_for,
    _normalize_contest_state,
    _ResolvedContest,
)
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from dk_results.services.snapshot_v3.normalize import money_to_cents, to_float, to_positions_paid, to_utc_iso
from dk_results.services.snapshot_v3.vip_normalize import (
    _build_unique_name_to_player_key_from_vip_lineups,
    _merge_unique_name_to_player_keys,
    _normalize_players,
    _normalize_top_remaining_players,
    _normalize_vip_lineup_rows,
)
from dk_results.vip_lineups import VipLineup, scorecard_facts_by_draftable_id


def _build_vip_points_by_entry(
    vip_lineup_rows: list[dict[str, Any]],
    vip_list: list[Any],
) -> dict[str, float | None]:
    """Map entry key to VIP points, preferring lineup rows then falling back to the VIP list."""
    vip_points_by_entry: dict[str, float | None] = {
        str(row.get("vip_entry_key") or row.get("entry_key")): to_float(row.get("pts"))
        for row in vip_lineup_rows
        if (row.get("vip_entry_key") or row.get("entry_key")) not in (None, "") and to_float(row.get("pts")) is not None
    }
    for vip in vip_list:
        if vip.player_id not in (None, "") and str(vip.player_id) not in vip_points_by_entry:
            vip_points_by_entry[str(vip.player_id)] = to_float(vip.pts)
    return vip_points_by_entry


def _compute_ownership_remaining_total(full_standings: list[dict[str, Any]]) -> float | None:
    """Average the non-null remaining-ownership totals across standings rows."""
    ownership_values = [
        row["ownership_remaining_total_pct"]
        for row in full_standings
        if row["ownership_remaining_total_pct"] is not None
    ]
    if not ownership_values:
        return None
    return sum(ownership_values) / len(ownership_values)


class FieldRemaining(NamedTuple):
    """Contest-field remaining mean and whether any entry is incomplete."""

    pct: float | None
    is_partial: bool


def _lineup_ownership_is_partial(user: Any) -> bool:
    lineup = getattr(getattr(user, "lineupobj", None), "lineup", None)
    if not lineup:
        return True
    return any(
        is_locked_slot(slot)
        or (slot.get("ownership") if isinstance(slot, Mapping) else getattr(slot, "ownership", None)) in (None, "")
        for slot in lineup
    )


def _compute_field_remaining(full_standings: list[dict[str, Any]], users: Iterable[Any]) -> FieldRemaining:
    """Return the contest-field mean and whether any entry is incomplete.

    Runs over the full, pre-truncation standings. A row is left out when its lineup
    could not be resolved, so it carries no remaining-ownership total. Included
    entries with hidden or unresolved slots also make the field incomplete.
    """
    is_partial = any(row["ownership_remaining_total_pct"] is None for row in full_standings) or any(
        _lineup_ownership_is_partial(user) for user in users
    )
    return FieldRemaining(pct=_compute_ownership_remaining_total(full_standings), is_partial=is_partial)


def _compute_vip_remaining_by_entry_key(full_standings: list[dict[str, Any]]) -> dict[str, float]:
    """Map entry key to ownership remaining for every VIP standings row.

    Built from the full, pre-truncation standings, so a VIP ranked below the
    standings limit still has a value.
    """
    return {
        str(row["entry_key"]): row["ownership_remaining_total_pct"]
        for row in full_standings
        if row["is_vip"] and row["entry_key"] not in (None, "") and row["ownership_remaining_total_pct"] is not None
    }


def _apply_truncation(
    full_standings: list[dict[str, Any]],
    standings_limit: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Cap standings to the limit and describe what was truncated."""
    total_before = len(full_standings)
    limit = standings_limit if standings_limit and standings_limit > 0 else None
    applied = bool(limit and total_before > limit)
    standings = full_standings[:limit] if applied and limit is not None else full_standings
    truncation = {
        "applied": applied,
        "limit": limit,
        "total_rows_before_truncation": total_before,
        "total_rows_after_truncation": len(standings),
    }
    return standings, truncation


def _add_live_golf(
    players: list[dict[str, Any]], sport_cls: type[Sport], live_golf: LiveGolfSource | None
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Golf pool rows with their Live golf, and the Cut distribution; other sports make no DataGolf request."""
    if live_golf is None or sport_cls.get_draftkings_sport() != "GOLF":
        return players, None
    players = live_golf.add_to(players)
    return players, live_golf.live_cut(players)


def assemble_source_bundle(
    *,
    sport_cls: type[Sport],
    resolved: _ResolvedContest,
    results: ContestStandings,
    vip_lineups: list[VipLineup],
    matchups: dict[str, str | None],
    leaderboard_payout_by_entry: dict[str, int],
    standings_limit: int,
    live_golf: LiveGolfSource | None,
) -> SourceBundle:
    """One contest's ``SourceBundle`` from what the collector read."""
    sport = sport_cls.name.lower()
    contest = resolved.contest
    state = _normalize_contest_state(contest.contest_state, contest.contest_completed)
    completed_at = _completed_at_for(contest, state)
    # The VIP points lookup and VIP normalization work on dict rows.
    vip_rows = [lineup.to_dict() for lineup in vip_lineups]
    metrics = _build_source_metrics(
        results,
        leaderboard_payout_by_entry=leaderboard_payout_by_entry,
        vip_lookup={vip.name for vip in results.vip_list},
        vip_points_by_entry=_build_vip_points_by_entry(vip_rows, results.vip_list),
        matchups=matchups,
        scorecard_facts=scorecard_facts_by_draftable_id(vip_lineups),
        standings_limit=standings_limit,
    )
    players, live_cut = _add_live_golf(metrics["players"], sport_cls, live_golf)
    players, player_keys = _normalize_players(players, sport)
    vip_rows = _normalize_vip_lineup_rows(vip_rows, metrics["standings"], sport, player_keys)
    player_keys = _merge_unique_name_to_player_keys(
        player_keys, _build_unique_name_to_player_key_from_vip_lineups(vip_rows)
    )
    return SourceBundle(
        sport=sport,
        contest_id=str(contest.dk_id),
        name=contest.name,
        state=state,
        start_time=to_utc_iso(contest.start_date),
        completed_at=str(completed_at) if completed_at else None,
        entry_fee_cents=money_to_cents(contest.entry_fee),
        prize_pool_cents=money_to_cents(contest.prize_pool),
        max_entries=contest.entries,
        max_entries_per_user=contest.max_entries_per_user,
        positions_paid=to_positions_paid(contest.positions_paid),
        selection_reason=_build_selection_reason(
            mode=resolved.mode,
            sport=sport_cls.name,
            min_entry_fee=sport_cls.sheet_min_entry_fee,
            keyword=sport_cls.keyword,
            selected_from_candidate_count=len(resolved.candidates),
            contest_id=int(contest.dk_id) if resolved.mode == "explicit_id" else None,
        ),
        cash_rank=metrics["cash_line"]["rank"],
        cash_points=metrics["cash_line"]["points"],
        players=players,
        standings=metrics["standings"],
        vip_lineups=vip_rows,
        train_clusters=metrics["train_clusters"],
        watchlist_entries=metrics["watchlist_entries"],
        top_remaining_players=_normalize_top_remaining_players(metrics["top_remaining_players"], player_keys),
        field_remaining_pct=metrics["field_remaining"].pct,
        field_remaining_is_partial=metrics["field_remaining"].is_partial,
        vip_remaining_by_entry_key=metrics["vip_remaining_by_entry_key"],
        vip_remaining_is_partial_by_entry_key=metrics["vip_remaining_is_partial_by_entry_key"],
        avg_salary_per_player_remaining=metrics["avg_salary_per_player_remaining"],
        non_cashing_user_count=results.non_cashing_users,
        non_cashing_avg_pmr=results.non_cashing_avg_pmr,
        live_cut=live_cut,
    )


def _build_source_metrics(
    results: Any,
    *,
    leaderboard_payout_by_entry: dict[str, int],
    vip_lookup: set[str],
    vip_points_by_entry: dict[str, float | None],
    matchups: dict[str, str | None],
    scorecard_facts: dict[str, dict[str, Any]],
    standings_limit: int,
) -> dict[str, Any]:
    full_standings = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry=leaderboard_payout_by_entry,
        vip_lookup=vip_lookup,
        vip_points_by_entry=vip_points_by_entry,
    )
    standings, _ = _apply_truncation(full_standings, standings_limit)
    vip_remaining_by_entry_key = _compute_vip_remaining_by_entry_key(full_standings)
    return {
        "players": sections.build_players(results, matchups=matchups, scorecard_facts=scorecard_facts),
        "field_remaining": _compute_field_remaining(full_standings, results.users),
        "vip_remaining_by_entry_key": vip_remaining_by_entry_key,
        "vip_remaining_is_partial_by_entry_key": {
            str(user.player_id): _lineup_ownership_is_partial(user)
            for user in results.users
            if str(user.player_id) in vip_remaining_by_entry_key
        },
        "avg_salary_per_player_remaining": average_remaining_salary(results.users),
        "top_remaining_players": sections.build_top_remaining_players(results),
        "watchlist_entries": sections.build_watchlist(full_standings),
        "standings": standings,
        "cash_line": sections.build_cash_line(results, full_standings),
        "train_clusters": sections.build_train_clusters(results),
    }
