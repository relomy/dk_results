"""Build snapshot v3 sport payloads from source bundles."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from dk_results.services.snapshot_v3.bundle import SourceBundle, to_legacy_dict
from dk_results.services.snapshot_v3.derive import (
    bundle_has_game_status,
    derive_avg_salary_per_player_remaining,
    derive_distance_to_cash,
    derive_non_cashing,
    derive_ownership_summary,
    derive_threat,
)
from dk_results.services.snapshot_v3.normalize import completed_at_field, live_cut_field, to_positions_paid


def _cash_line_type(cash_line: dict[str, Any]) -> str:
    raw_cutoff_type = str(cash_line.get("cutoff_type") or "").strip().lower()
    if raw_cutoff_type in {"positions_paid", "rank"}:
        return "rank"
    return "points" if raw_cutoff_type == "points" else "unknown"


def _cash_line_metric(cash_line: dict[str, Any]) -> dict[str, Any] | None:
    cutoff_type = _cash_line_type(cash_line)
    # A cutoff the collector could not determine is omitted, never null.
    cutoffs = {
        key: value
        for key, value in (("rank_cutoff", cash_line.get("rank")), ("points_cutoff", cash_line.get("points")))
        if value is not None
    }
    if not cutoffs or (cutoff_type != "unknown" and f"{cutoff_type}_cutoff" not in cutoffs):
        return None
    return {"cutoff_type": cutoff_type, **cutoffs}


def _build_contest(bundle: SourceBundle, raw_bundle: dict[str, Any], generated_at: str) -> dict[str, Any]:
    has_game_status = bundle_has_game_status(raw_bundle)
    contest = _build_contest_fields(bundle, has_game_status)
    if has_game_status:
        _add_ownership_watchlist(contest, bundle)
    _add_live_metrics(contest, bundle, derive_avg_salary_per_player_remaining(raw_bundle), generated_at)
    _add_derived_metrics(contest, raw_bundle, generated_at)
    return contest


def _build_contest_fields(bundle: SourceBundle, has_game_status: bool) -> dict[str, Any]:
    sport, contest_id = bundle.sport, bundle.contest_id
    positions_paid = to_positions_paid(bundle.positions_paid)
    return {
        "contest_id": contest_id,
        "contest_key": f"{sport}:{contest_id}" if sport and contest_id else None,
        "name": bundle.name,
        "sport": sport,
        "contest_type": "classic",
        "start_time": bundle.start_time,
        "state": bundle.state,
        "currency": "USD",
        "max_entries": bundle.max_entries,
        "max_entries_per_user": bundle.max_entries_per_user,
        "standings": _build_standings(bundle, has_game_status),
        "vip_lineups": _rows(bundle.vip_lineups),
        "train_clusters": _rows(bundle.train_clusters),
        "entry_fee_cents": bundle.entry_fee_cents,
        "prize_pool_cents": bundle.prize_pool_cents,
        **({} if positions_paid is None else {"positions_paid": positions_paid}),
        **completed_at_field(bundle.completed_at),
    }


def _rows(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def _build_standings(bundle: SourceBundle, has_game_status: bool) -> list[dict[str, Any]]:
    return [
        {
            key: value
            for key, value in row.items()
            if key != "ownership_remaining_total_pct" or (has_game_status and value is not None)
        }
        for row in bundle.standings
    ]


def _add_ownership_watchlist(contest: dict[str, Any], bundle: SourceBundle) -> None:
    watchlist: dict[str, Any] = {"entries": _rows(bundle.watchlist_entries)}
    if bundle.field_remaining_pct is not None:
        watchlist["ownership_remaining_total_pct"] = bundle.field_remaining_pct
    if watchlist["entries"] or "ownership_remaining_total_pct" in watchlist:
        contest["ownership_watchlist"] = watchlist


def _add_live_metrics(
    contest: dict[str, Any], bundle: SourceBundle, avg_salary_remaining: float | None, generated_at: str
) -> None:
    live_metrics: dict[str, Any] = {}
    cash_line_metric = _cash_line_metric(
        {"cutoff_type": "positions_paid", "rank": bundle.cash_rank, "points": bundle.cash_points}
    )
    if cash_line_metric is not None:
        live_metrics["cash_line"] = cash_line_metric

    if avg_salary_remaining is not None:
        live_metrics["avg_salary_per_player_remaining"] = avg_salary_remaining

    if live_metrics:
        live_metrics["updated_at"] = generated_at
        contest["live_metrics"] = live_metrics


def _add_derived_metrics(contest: dict[str, Any], raw_bundle: dict[str, Any], generated_at: str) -> None:
    derived = {
        "distance_to_cash": derive_distance_to_cash(raw_bundle),
        "non_cashing": derive_non_cashing(raw_bundle),
        "ownership_summary": derive_ownership_summary(raw_bundle),
        "threat": derive_threat(raw_bundle),
    }
    # Each derive step returns None when it has nothing to publish.
    metrics: dict[str, Any] = {name: metric for name, metric in derived.items() if metric is not None}
    if metrics:
        metrics["updated_at"] = generated_at
        contest["metrics"] = metrics


def build_sport_payload(bundle: SourceBundle, generated_at: str) -> dict[str, Any]:
    """One contest's ``SourceBundle`` to its sport payload, running every derive step."""
    # Derive still reads the dict bundle (relomy/dk_results#348).
    contest = _build_contest(bundle, to_legacy_dict(bundle), generated_at)
    contest_id = str(contest.get("contest_id") or "")
    contest_key = str(contest.get("contest_key") or "")

    return {
        **live_cut_field(None if bundle.live_cut is None else dict(bundle.live_cut)),
        "status": "ok",
        "updated_at": generated_at,
        "players": _rows(bundle.players),
        "primary_contest": {
            "contest_id": contest_id,
            "contest_key": contest_key,
            "selection_reason": dict(bundle.selection_reason),
            "selected_at": generated_at,
        },
        "contests": [contest],
    }
