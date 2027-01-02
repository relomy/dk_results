"""Player keys and VIP lineup rows for the source bundle (pure).

Gives pool players, VIP lineup slots and top-remaining rows a ``player_key``: a composite key for a pool
row; for a VIP slot or top-remaining row, the key of the one player with that name, else (VIP slots only)
a composite key of its own.
"""

from __future__ import annotations

from typing import Any

from dk_results.domain.lineup import normalize_name as strip_accents
from dk_results.domain.slot_listings import SlotListings
from dk_results.services.snapshot_v3.normalize import (
    LOCKED_PLAYER_NAME,
    is_live_time_status,
    normalize_name,
    slug,
    to_float,
    to_int,
)
from dk_results.vip_lineups import VipLineup, VipPlayer


def _derive_composite_player_key(sport: str, name: str, team: str, position: str, salary: Any) -> str | None:
    name_slug = slug(name)
    if not name_slug:
        return None
    salary_num = to_float(salary)
    salary_part = str(round(salary_num)) if salary_num is not None else "na"
    return f"{sport.lower()}:{name_slug}:{slug(team) or 'na'}:{salary_part}:{slug(position) or 'na'}"


def _lookup_name(name: str) -> str:
    """The form names are matched in: trimmed, lowercased and without accents, as pool names are."""
    return strip_accents(normalize_name(name))


def _slot_pool_key(name: str, pool_keys: dict[str, str], slot_listings: SlotListings) -> str | None:
    """The pool ``player_key`` a VIP slot takes by name, or None.

    An accented name gets none when the salary file lists two players under it without accents: ``players[]``
    holds only one of them, so its key may be the other player's.
    """
    stripped = strip_accents(name)
    ids_per_player = 2 if slot_listings.has_captain_slot else 1
    if stripped != name and len(slot_listings.draftable_ids(stripped)) > ids_per_player:
        return None
    return pool_keys.get(_lookup_name(name))


def _with_player_key(row: dict[str, Any], key: str | None) -> dict[str, Any]:
    """A copy of ``row``, with ``player_key`` when there is a key."""
    return dict(row) if key is None else {**row, "player_key": key}


def _unique_keys_by_name(rows: list[dict[str, Any]], name_field: str) -> dict[str, str]:
    """Lookup name to ``player_key``, for the names the keyed rows give exactly one key."""
    keys_by_name: dict[str, set[str]] = {}
    for row in rows:
        if "player_key" in row:
            keys_by_name.setdefault(_lookup_name(row[name_field]), set()).add(row["player_key"])
    return {name: next(iter(keys)) for name, keys in keys_by_name.items() if len(keys) == 1}


def normalize_players(rows: list[dict[str, Any]], sport: str) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The pool rows, each with its composite key, and the lookup of unambiguous names."""
    players: list[dict[str, Any]] = []
    for row in rows:
        player_key = _derive_composite_player_key(sport, row["name"], row["team"], row["position"], row["salary"])
        players.append(_with_player_key(row, player_key))
    return players, _unique_keys_by_name(players, "name")


def add_train_lineup_keys(clusters: list[dict[str, Any]], pool_keys: dict[str, str]) -> list[dict[str, Any]]:
    """Copies of the train clusters, each revealed lineup slot carrying its pool ``player_key`` when there is one."""

    def keyed(slot: dict[str, Any]) -> dict[str, Any]:
        if slot["is_locked"]:
            return dict(slot)
        return _with_player_key(slot, pool_keys.get(_lookup_name(slot["player_name"])))

    return [
        {**cluster, "lineup": [keyed(slot) for slot in cluster["lineup"]]} if "lineup" in cluster else dict(cluster)
        for cluster in clusters
    ]


def normalize_vip_lineup_rows(
    lineups: list[VipLineup], sport: str, pool_keys: dict[str, str], slot_listings: SlotListings
) -> list[dict[str, Any]]:
    rows = [_normalize_vip_lineup_row(lineup, sport, pool_keys, slot_listings) for lineup in lineups]
    # The fetcher returns lineups in worker-thread completion order; emit a stable order instead.
    return sorted(rows, key=_vip_lineup_order)


def _vip_lineup_order(row: dict[str, Any]) -> tuple[bool, int, bool, str, str]:
    """Rank ascending, then ``vip_entry_key``, then ``display_name``; a missing rank or key sorts last."""
    rank, vip_entry_key = row.get("rank"), row.get("vip_entry_key")
    return (rank is None, rank or 0, vip_entry_key is None, vip_entry_key or "", row.get("display_name", ""))


def _normalize_vip_lineup_row(
    lineup: VipLineup, sport: str, pool_keys: dict[str, str], slot_listings: SlotListings
) -> dict[str, Any]:
    row: dict[str, Any] = _normalize_vip_identity(lineup.user, lineup.entry_key)
    row.update(_normalize_vip_figures(lineup))
    players_live = [
        slot
        for player in lineup.players
        if (slot := _normalize_vip_player_slot(player, sport, pool_keys, slot_listings)) is not None
    ]
    if players_live:
        row["players_live"] = players_live
    return row


def _normalize_vip_figures(lineup: VipLineup) -> dict[str, Any]:
    """Coerce fetched VIP rank/points/PMR to numbers; omit any that do not parse."""
    figures = {"rank": to_int(lineup.rank), "points": to_float(lineup.pts), "pmr": to_float(lineup.pmr)}
    return {key: value for key, value in figures.items() if value is not None}


def _normalize_vip_identity(display_name: str, entry_key: str) -> dict[str, str]:
    identity = (("display_name", display_name), ("entry_key", entry_key), ("vip_entry_key", entry_key))
    return {key: value for key, value in identity if value}


def _normalize_vip_player_slot(
    player: VipPlayer, sport: str, pool_keys: dict[str, str], slot_listings: SlotListings
) -> dict[str, Any] | None:
    player_name = player.name.strip()
    if not player_name:
        return None
    live_slot: dict[str, Any] = {"slot": player.pos, "player_name": player_name}
    if player.name == LOCKED_PLAYER_NAME:
        live_slot["is_locked"] = True
        return live_slot

    player_key = _slot_pool_key(player_name, pool_keys, slot_listings) or _derive_composite_player_key(
        sport, player_name, "", player.pos, player.salary
    )
    if player_key is not None:
        live_slot["player_key"] = player_key
    if player.salary is not None:
        live_slot["salary"] = player.salary
    live_slot["is_live"] = is_live_time_status(player.time_status)
    return live_slot


def build_unique_name_to_player_key_from_vip_lineups(vip_rows: list[dict[str, Any]]) -> dict[str, str]:
    return _unique_keys_by_name([slot for row in vip_rows for slot in row.get("players_live", [])], "player_name")


def normalize_top_remaining_players(
    rows: list[dict[str, Any]], unique_name_to_player_key: dict[str, str]
) -> list[dict[str, Any]]:
    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        player_key = unique_name_to_player_key.get(_lookup_name(row["player_name"]))
        normalized_rows.append(_with_player_key(row, player_key))
    return normalized_rows
