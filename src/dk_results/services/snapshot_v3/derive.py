"""Pure derive helpers for snapshot v3 metrics."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from dk_results.analytics.game_status import UNKNOWN, classify_game_status, is_locked_slot, sport_has_game_status
from dk_results.domain.contest_standings import NON_CASHING_TALLY_SPORTS
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.models.metrics import (
    FIELD_REMAINING_SCOPE,
    FIELD_REMAINING_SOURCE,
    LEVERAGE_SEMANTICS,
    OWNERSHIP_SUMMARY_SCOPE,
    OWNERSHIP_SUMMARY_SOURCE,
    TOP_REMAINING_PLAYERS_LIMIT,
)
from dk_results.services.snapshot_v3.normalize import to_float, to_int


def _sorted_vip_rows(vip_lineups: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        vip_lineups,
        key=lambda row: (
            str(row.get("vip_entry_key", "")),
            str(row.get("entry_key", "")),
            str(row.get("display_name", "")),
        ),
    )


def _vip_identity(row: dict[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in ("vip_entry_key", "entry_key", "display_name") if row.get(key) not in (None, "")}


def _build_distance_to_cash_entry(
    row: dict[str, Any], cutoff_points: float | None, rank_cutoff: int | None
) -> dict[str, Any] | None:
    current_points = to_float(row.get("points"))
    if current_points is None or cutoff_points is None:
        return None

    entry = _vip_identity(row)
    entry["points_delta"] = round(current_points - cutoff_points, 2)

    current_rank = to_int(row.get("rank"))
    if rank_cutoff is not None and current_rank is not None:
        entry["rank_delta"] = rank_cutoff - current_rank

    return entry


def derive_distance_to_cash(bundle: SourceBundle) -> dict[str, Any] | None:
    cutoff_points = bundle.cash_points
    per_vip = [
        entry
        for row in _sorted_vip_rows(bundle.vip_lineups)
        if (entry := _build_distance_to_cash_entry(row, cutoff_points, bundle.cash_rank)) is not None
    ]

    if not per_vip:
        return None

    metric: dict[str, Any] = {"per_vip": per_vip}
    if cutoff_points is not None:
        metric["cutoff_points"] = cutoff_points
    return metric


def _iter_vip_lineup_player_keys(vip_lineups: Sequence[dict[str, Any]]) -> Iterable[str]:
    for lineup_row in vip_lineups:
        yield from _iter_lineup_player_keys(lineup_row.get("players_live", []))


def _iter_lineup_player_keys(slots: list[dict[str, Any]]) -> Iterable[str]:
    seen_in_lineup: set[str] = set()
    for slot in slots:
        if is_locked_slot(slot):
            continue
        player_key = slot.get("player_key")
        if player_key in (None, ""):
            continue
        normalized_key = str(player_key)
        if normalized_key in seen_in_lineup:
            continue
        seen_in_lineup.add(normalized_key)
        yield normalized_key


def _build_threat_row(
    row: dict[str, Any], vip_counts: dict[str, int], seen_player_keys: set[str]
) -> dict[str, Any] | None:
    player_key = row.get("player_key")
    player_name = row.get("player_name")
    if player_name in (None, "") or player_key in (None, ""):
        return None

    normalized_key = str(player_key)
    if normalized_key in seen_player_keys:
        raise ValueError(f"duplicate player_key in threat rows: {normalized_key}")
    seen_player_keys.add(normalized_key)

    ownership_remaining_pct = to_float(row.get("ownership_remaining_pct"))
    threat_row: dict[str, Any] = {
        "player_key": normalized_key,
        "player_name": str(player_name),
        "vip_count": int(vip_counts.get(normalized_key, 0)),
    }
    if ownership_remaining_pct is not None:
        threat_row["ownership_remaining_pct"] = round(ownership_remaining_pct, 2)
    return threat_row


def _count_vip_lineup_players(vip_lineups: Sequence[dict[str, Any]]) -> dict[str, int]:
    vip_counts: dict[str, int] = {}
    for player_key in _iter_vip_lineup_player_keys(vip_lineups):
        vip_counts[player_key] = vip_counts.get(player_key, 0) + 1
    return vip_counts


def _threat_sort_key(row: dict[str, Any]) -> tuple[bool, float, str]:
    return (
        row.get("ownership_remaining_pct") is None,
        -row.get("ownership_remaining_pct", 0.0),
        row["player_key"],
    )


def _derive_top_swing_players(bundle: SourceBundle) -> list[dict[str, Any]]:
    if not bundle_has_game_status(bundle):
        return []
    vip_counts = _count_vip_lineup_players(bundle.vip_lineups)

    seen_player_keys: set[str] = set()
    top_swing_players = [
        threat_row
        for row in bundle.top_remaining_players
        if (threat_row := _build_threat_row(row, vip_counts, seen_player_keys)) is not None
    ]
    top_swing_players.sort(key=_threat_sort_key)
    return top_swing_players


def derive_threat(bundle: SourceBundle) -> dict[str, Any] | None:
    """Combine top swing players, field remaining and VIP leverage; None when all are absent."""

    threat: dict[str, Any] = {}
    top_swing_players = _derive_top_swing_players(bundle)
    if top_swing_players:
        threat["top_swing_players"] = top_swing_players
    field_remaining = derive_field_remaining(bundle)
    if field_remaining is not None:
        threat.update(field_remaining)
        leverage = derive_vip_vs_field_leverage(bundle, field_remaining["field_remaining_pct"])
        if leverage:
            threat["vip_vs_field_leverage"] = leverage
    return threat or None


def bundle_has_game_status(bundle: SourceBundle) -> bool:
    """Return True when any player in the bundle's pool carries a Game status.

    False means the sport has no Game status (today: golf), so every
    "remaining" and "in play" metric must be omitted.
    """

    return sport_has_game_status(row.get("game_status") for row in bundle.players)


def derive_field_remaining(bundle: SourceBundle) -> dict[str, Any] | None:
    """Return the contest-field remaining threat fields, or None when they are omitted.

    The collector computes the mean over the full, pre-truncation standings.
    Omitted for a sport with no Game status, or when no row had a resolvable lineup.
    """

    if bundle.field_remaining_pct is None or not bundle_has_game_status(bundle):
        return None
    return {
        "leverage_semantics": LEVERAGE_SEMANTICS,
        "field_remaining_scope": FIELD_REMAINING_SCOPE,
        "field_remaining_source": FIELD_REMAINING_SOURCE,
        "field_remaining_pct": round(bundle.field_remaining_pct, 2),
        "field_remaining_is_partial": bundle.field_remaining_is_partial,
    }


def _build_leverage_row(
    vip_row: dict[str, Any],
    remaining_by_entry: Mapping[str, float],
    partial_by_entry: Mapping[str, bool],
    field_remaining_pct: float,
) -> dict[str, Any] | None:
    entry_key = vip_row.get("entry_key")
    if (
        entry_key in (None, "")
        or vip_row.get("vip_entry_key") in (None, "")
        or vip_row.get("display_name") in (None, "")
    ):
        return None
    vip_remaining = remaining_by_entry.get(str(entry_key))
    if vip_remaining is None:
        return None
    vip_remaining_pct = round(vip_remaining, 2)
    return {
        "vip_entry_key": vip_row["vip_entry_key"],
        "entry_key": entry_key,
        "display_name": vip_row["display_name"],
        "vip_remaining_pct": vip_remaining_pct,
        "field_remaining_pct": field_remaining_pct,
        "uniqueness_delta_pct": round(field_remaining_pct - vip_remaining_pct, 2),
        "is_partial": partial_by_entry.get(str(entry_key), False),
    }


def derive_vip_vs_field_leverage(bundle: SourceBundle, field_remaining_pct: float) -> list[dict[str, Any]]:
    """One row per tracked VIP matched to a standings row by entry key; unmatched VIPs are left out.

    The collector keys VIP remaining by entry key from the full, pre-truncation
    standings, so a VIP ranked below the standings limit is still matched.
    """

    return [
        row
        for vip_row in _sorted_vip_rows(bundle.vip_lineups)
        if (
            row := _build_leverage_row(
                vip_row,
                bundle.vip_remaining_by_entry_key,
                bundle.vip_remaining_is_partial_by_entry_key,
                field_remaining_pct,
            )
        )
        is not None
    ]


def derive_avg_salary_per_player_remaining(bundle: SourceBundle) -> float | None:
    """Return the collector's average salary remaining, or None when it is omitted."""

    value = bundle.avg_salary_per_player_remaining
    if value is None or not bundle_has_game_status(bundle):
        return None
    return round(value, 2)


def _build_top_remaining_players(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    top_players: list[dict[str, Any]] = []
    for row in rows:
        if row.get("player_name") in (None, ""):
            continue
        ownership_remaining_pct = to_float(row.get("ownership_remaining_pct"))
        if ownership_remaining_pct is None:
            continue
        top_players.append(
            {"player_name": str(row["player_name"]), "ownership_remaining_pct": round(ownership_remaining_pct, 2)}
        )
    return top_players[:TOP_REMAINING_PLAYERS_LIMIT]


def _has_non_cashing_player_tally(bundle: SourceBundle) -> bool:
    return bundle_has_game_status(bundle) and bundle.sport in {sport.lower() for sport in NON_CASHING_TALLY_SPORTS}


def derive_non_cashing(bundle: SourceBundle) -> dict[str, Any] | None:
    users_not_cashing = bundle.non_cashing_user_count
    avg_pmr_remaining = bundle.non_cashing_avg_pmr
    if users_not_cashing is None or users_not_cashing <= 0 or avg_pmr_remaining is None:
        return None

    metric: dict[str, Any] = {
        "users_not_cashing": users_not_cashing,
        "avg_pmr_remaining": round(avg_pmr_remaining, 2),
    }
    if _has_non_cashing_player_tally(bundle):
        metric["top_remaining_players"] = _build_top_remaining_players(bundle.top_remaining_players)
    return metric


def _player_rows_by_key(players: Sequence[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    rows: dict[str, dict[str, Any]] = {}
    for row in players:
        if row.get("player_key") not in (None, ""):
            rows.setdefault(str(row["player_key"]), row)
    return rows


def _slot_ownership(slot: dict[str, Any], players: dict[str, dict[str, Any]]) -> tuple[float, bool, bool] | None:
    """Return (ownership, in_play, known_status) for a usable slot, else None."""

    if is_locked_slot(slot):
        return None
    player = players.get(str(slot.get("player_key")))
    ownership = to_float(player.get("ownership_pct")) if player else None
    if player is None or ownership is None:
        return None
    status = classify_game_status(player.get("game_status"))
    return ownership, bool(status.in_play), status is not UNKNOWN


def _summarize_vip_ownership(
    row: dict[str, Any], slots: list[dict[str, Any]], players: dict[str, dict[str, Any]], has_game_status: bool
) -> dict[str, Any]:
    total = 0.0
    in_play = 0.0
    is_partial = False
    for slot in slots:
        usable = _slot_ownership(slot, players)
        if usable is None:
            is_partial = True
            continue
        ownership, slot_in_play, known_status = usable
        total += ownership
        in_play += ownership if slot_in_play else 0.0
        is_partial = is_partial or not known_status
    summary: dict[str, Any] = {
        key: row[key] for key in ("vip_entry_key", "entry_key", "display_name") if row.get(key) not in (None, "")
    }
    summary["total_ownership_pct"] = round(total, 2)
    if has_game_status:
        summary["ownership_in_play_pct"] = round(in_play, 2)
    summary["is_partial"] = is_partial
    return summary


def derive_ownership_summary(bundle: SourceBundle) -> dict[str, Any] | None:
    """Per-VIP total ownership and ownership in play, looked up in ``players[]``.

    A slot is partial when locked, unmatched to a player (or one without
    ownership), or when its Game status is unknown, including golf-like pools.
    Omitted when no tracked VIP has a lineup.
    """

    players = _player_rows_by_key(bundle.players)
    has_game_status = bundle_has_game_status(bundle)
    per_vip = [
        _summarize_vip_ownership(row, slots, players, has_game_status)
        for row in _sorted_vip_rows(bundle.vip_lineups)
        if row.get("vip_entry_key") not in (None, "") and (slots := row.get("players_live"))
    ]
    if not per_vip:
        return None
    return {"source": OWNERSHIP_SUMMARY_SOURCE, "scope": OWNERSHIP_SUMMARY_SCOPE, "per_vip": per_vip}
