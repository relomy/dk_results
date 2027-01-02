"""Pure builders for snapshot-v3 collection sections.

Each function turns a parsed ``ContestStandings`` (plus already-derived VIP/payout
lookups) into one section of the source bundle. They are deliberately free
of IO so the collector's orchestration can stay a readable top-to-bottom pipeline
and each section can be unit-tested in isolation.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Mapping
from typing import Any

from dk_results.analytics.contest_metrics import remaining_ownership
from dk_results.analytics.trainfinder import TrainCluster, TrainFinder
from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.game_status import classify_slot_game_status
from dk_results.domain.lineup import LineupSlot, LockedSlot
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.services.snapshot_v3.normalize import to_float

SALARY_LIMIT = 40000


def _rank_numeric(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        text = str(value).strip().upper()
        if text.startswith("T"):
            try:
                return int(text[1:])
            except ValueError:
                return None
    return None


def _lineup_signature(user: Any) -> str:
    lineup_obj = getattr(user, "lineupobj", None)
    if not lineup_obj:
        return ""
    names = [getattr(player, "name", "").strip() for player in lineup_obj.lineup]
    return "|".join(names)


def _train_slot(slot: LineupSlot) -> dict[str, Any]:
    if isinstance(slot, LockedSlot):
        return {"slot": slot.pos, "is_locked": True}
    return {"slot": slot.pos, "player_name": slot.name, "salary": slot.salary, "is_locked": False}


def _train_lineup_field(members: list[Any]) -> dict[str, Any]:
    """``lineup``: the first member's slots in roster order, left out unless they cover the sport's roster.

    Each declared slot needs at least its declared count, and no other label may appear. Some sports declare only a
    stand-in roster (``PGAShowdown`` is one ``G``), so their real lineups hold more.
    """
    user = members[0] if members else None
    lineup_obj = getattr(user, "lineupobj", None)
    sport = getattr(lineup_obj, "sport_obj", None)
    if not lineup_obj or not sport:
        return {}
    held, declared = Counter(slot.pos for slot in lineup_obj.lineup), Counter(sport.positions)
    if held.keys() != declared.keys() or not held >= declared:
        return {}
    return {"lineup": [_train_slot(slot) for slot in lineup_obj.lineup]}


def _cluster_id_from_signature(signature: str) -> str:
    return hashlib.sha1(signature.encode("utf-8")).hexdigest()[:12]


def _is_user_cashing(
    *,
    is_vip: bool,
    vip_points: Any,
    payout_cents: Any,
    points: Any,
    cash_points_cutoff: Any,
) -> bool:
    if is_vip and isinstance(vip_points, (int, float)) and isinstance(cash_points_cutoff, (int, float)):
        return float(vip_points) >= float(cash_points_cutoff)
    if isinstance(payout_cents, int):
        return payout_cents > 0
    if isinstance(points, (int, float)) and isinstance(cash_points_cutoff, (int, float)):
        return float(points) >= float(cash_points_cutoff)
    return False


def _ownership_remaining_total_pct(user: Any) -> float | None:
    lineup = getattr(getattr(user, "lineupobj", None), "lineup", None)
    if not lineup:
        return None
    return remaining_ownership(lineup)


def _build_standings_row(
    user: Any,
    *,
    cash_points_cutoff: Any,
    leaderboard_payout_by_entry: dict[str, int],
    vip_lookup: set[str],
    vip_points_by_entry: dict[str, Any],
) -> dict[str, Any]:
    parsed_rank = _rank_numeric(user.rank)
    points = to_float(user.pts)
    entry_key = user.player_id
    payout_cents = leaderboard_payout_by_entry.get(str(entry_key)) if entry_key else None
    is_vip = user.name in vip_lookup
    vip_points = vip_points_by_entry.get(str(entry_key)) if entry_key else None
    is_cashing = _is_user_cashing(
        is_vip=is_vip,
        vip_points=vip_points,
        payout_cents=payout_cents,
        points=points,
        cash_points_cutoff=cash_points_cutoff,
    )
    return {
        "rank": parsed_rank if parsed_rank is not None else user.rank,
        "entry_key": entry_key,
        "username": user.name,
        "pmr": to_float(user.pmr),
        "points": points,
        "payout_cents": payout_cents,
        "is_cashing": is_cashing,
        "ownership_remaining_total_pct": _ownership_remaining_total_pct(user),
        "remaining_salary": user.salary,
        "is_vip": is_vip,
    }


def _standings_sort_key(item: dict[str, Any]) -> tuple[bool, int, str, str, str]:
    rank_numeric = _rank_numeric(item["rank"])
    return (
        item["rank"] is None,
        rank_numeric if rank_numeric is not None else 10**9,
        str(item["rank"] if item["rank"] is not None else ""),
        str(item["username"] or ""),
        str(item["entry_key"] or ""),
    )


def build_standings_rows(
    results: ContestStandings,
    *,
    leaderboard_payout_by_entry: dict[str, int],
    vip_lookup: set[str],
    vip_points_by_entry: dict[str, Any],
) -> list[dict[str, Any]]:
    """Build the sorted per-user standings rows (cashing, ownership, payout)."""
    cash_points_cutoff = results.min_cash_pts if results.min_rank > 0 else None
    standings = [
        _build_standings_row(
            user,
            cash_points_cutoff=cash_points_cutoff,
            leaderboard_payout_by_entry=leaderboard_payout_by_entry,
            vip_lookup=vip_lookup,
            vip_points_by_entry=vip_points_by_entry,
        )
        for user in results.users
    ]
    standings.sort(key=_standings_sort_key)
    return standings


CAPTAIN_POOL_FACTS = ("stats_text", "time_remaining_minutes")
"""Scorecard facts of a Captain listing that are not multiplied, so safe to show on the pool row.

Points and projection are left out: a Captain scores 1.5x (#388)."""


def _captain_facts_by_name(
    slot_listings: SlotListings, scorecard_facts: Mapping[str, Mapping[str, Any]] | None
) -> dict[str, dict[str, Any]]:
    """Unmultiplied facts of each person's Captain listing, from the Scorecards that hold it."""
    by_name: dict[str, dict[str, Any]] = {}
    for draftable_id, facts in sorted((scorecard_facts or {}).items()):
        listing = slot_listings.owner(draftable_id)
        if listing is None or not listing.is_captain:
            continue
        merged = by_name.setdefault(listing.name, {})
        for key in CAPTAIN_POOL_FACTS:
            if key in facts:
                merged.setdefault(key, facts[key])
    return by_name


def _classic_named_facts(
    results: ContestStandings, facts_by_name: Mapping[str, Mapping[str, Any]] | None
) -> Mapping[str, Mapping[str, Any]]:
    """Name-keyed facts for the pool's classic players; empty when any listing is a Captain's (Showdown).

    A name the salary file lists under two draftable IDs is two players, so it is left out.
    """
    if not facts_by_name or results.slot_listings.has_captain_slot:
        return {}
    return {name: facts for name, facts in facts_by_name.items() if len(results.slot_listings.draftable_ids(name)) <= 1}


def _scorecard_pool_facts(
    player: Player,
    scorecard_facts: Mapping[str, Mapping[str, Any]] | None,
    named_facts: Mapping[str, Mapping[str, Any]],
) -> Mapping[str, Any]:
    """The Scorecard facts by name, each field overridden by the draftable ID the salary file lists when it has one."""
    return {**named_facts.get(player.name, {}), **(scorecard_facts or {}).get(player.draftable_id or "", {})}


def _pool_enrichment(
    player: Player,
    matchups: Mapping[str, str | None] | None,
    scorecard_facts: Mapping[str, Mapping[str, Any]] | None,
    captain_facts: Mapping[str, Mapping[str, Any]],
    named_facts: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    """Fields joined onto a pool row by draftable ID, and by name for Captain-only and other-slot facts."""
    draftable_id = player.draftable_id or ""
    extra: dict[str, Any] = dict(captain_facts.get(player.name, {}))
    if player.captain_ownership is not None:
        extra["captain_ownership_pct"] = player.captain_ownership * 100
    extra.update(_scorecard_pool_facts(player, scorecard_facts, named_facts))
    matchup = (matchups or {}).get(draftable_id)
    if matchup:
        extra["matchup"] = matchup
    return extra


def _player_row(
    player: Player,
    matchups: Mapping[str, str | None] | None,
    scorecard_facts: Mapping[str, Mapping[str, Any]] | None,
    captain_facts: Mapping[str, Mapping[str, Any]],
    named_facts: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    return {
        "name": player.name,
        "position": player.pos,
        "roster_positions": list(player.roster_pos),
        "salary": player.salary,
        "team": player.team_abbv,
        "game_status": player.game_info,
        "ownership_pct": float(player.ownership) * 100,
        "fantasy_points": player.fpts,
        "value": player.value,
        **_pool_enrichment(player, matchups, scorecard_facts, captain_facts, named_facts),
    }


def _fill_stats_text(players: list[dict[str, Any]], extra_stats: Mapping[str, str] | None) -> None:
    for row in players:
        if text := (extra_stats or {}).get(row["name"]):
            row.setdefault("stats_text", text)


def build_players(
    results: ContestStandings,
    *,
    matchups: Mapping[str, str | None] | None = None,
    scorecard_facts: Mapping[str, Mapping[str, Any]] | None = None,
    scorecard_facts_by_name: Mapping[str, Mapping[str, Any]] | None = None,
    extra_stats: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    """Build the sorted player rows for the snapshot.

    ``matchups`` maps draftable ID to Matchup (from draftables). ``matchup`` is
    present only when a player's Matchup is known; it is never filled from
    ``game_status``. ``scorecard_facts`` maps draftable ID to the facts the VIP
    Scorecards carry for that player; they are merged onto the matching row. A
    Showdown Captain's Scorecard facts that are not multiplied (stats text, time
    remaining) are merged onto the person's row too, the UTIL/FLEX listing's facts
    winning. ``scorecard_facts_by_name`` carries the same facts by player name: a
    classic Scorecard lists each roster slot under its own draftable ID, so a
    player held only in a secondary slot (FLEX, UTIL) is matched by name. It
    applies only to a classic player, one salary-file listing whose name is not a
    Captain's; Showdown keeps its draftable ID join. ``extra_stats`` (name -> stat
    line, from non-VIP lineups) fills ``stats_text`` only where the Scorecards above
    gave none.
    """
    captain_facts = _captain_facts_by_name(results.slot_listings, scorecard_facts)
    named_facts = _classic_named_facts(results, scorecard_facts_by_name)
    players = [
        _player_row(player, matchups, scorecard_facts, captain_facts, named_facts)
        for player in results.players.values()
    ]
    _fill_stats_text(players, extra_stats)
    players.sort(
        key=lambda item: (
            item["position"] or "",
            item["name"] or "",
            int(item["salary"] or 0),
        )
    )
    return players


def build_top_remaining_players(results: ContestStandings) -> list[dict[str, Any]]:
    """Build the top-10 non-cashing player ownership rows."""
    top_remaining_players: list[dict[str, Any]] = []
    if results.non_cashing_users > 0:
        for name, count in results.non_cashing_players.items():
            if classify_slot_game_status(results.players.get(name)).remaining is False:
                continue
            top_remaining_players.append(
                {
                    "player_name": name,
                    "ownership_remaining_pct": (float(count) / results.non_cashing_users) * 100,
                }
            )
    top_remaining_players.sort(key=lambda item: (-item["ownership_remaining_pct"], item["player_name"]))
    return top_remaining_players[:10]


def build_watchlist(full_standings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Build the top-10 watchlist ordered by remaining ownership."""
    watchlist_entries: list[dict[str, Any]] = []
    for row in sorted(
        full_standings,
        key=lambda item: (
            -(float(item["ownership_remaining_total_pct"]))
            if isinstance(item.get("ownership_remaining_total_pct"), (int, float))
            else float("-inf"),
            _rank_numeric(item.get("rank")) if _rank_numeric(item.get("rank")) is not None else 10**9,
            str(item.get("username") or ""),
        ),
    ):
        ownership_remaining_pct = row.get("ownership_remaining_total_pct")
        if not isinstance(ownership_remaining_pct, (int, float)):
            continue
        watchlist_entries.append(
            {
                "entry_key": row.get("entry_key"),
                "display_name": row.get("username"),
                "ownership_remaining_pct": ownership_remaining_pct,
                "current_rank": _rank_numeric(row.get("rank")),
                "current_points": to_float(row.get("points")),
                "pmr": to_float(row.get("pmr")),
            }
        )
    return watchlist_entries[:10]


def build_cash_line(results: ContestStandings) -> dict[str, Any]:
    """Build the cash-line summary: the cutoff rank and points."""
    cash_rank = results.min_rank if results.min_rank > 0 else None
    cash_points = results.min_cash_pts if cash_rank is not None else None
    return {"rank": cash_rank, "points": cash_points}


def _make_cluster_ids_unique(train_clusters: list[dict[str, Any]]) -> None:
    """Give clusters that share a `cluster_id` distinct ids, independent of rank or list order.

    The cluster holding the smallest entry key keeps the bare id; each other one hashes its signature with its own
    smallest entry key, so the id stays stable while the cluster's entries do.
    """
    by_id: dict[str, list[dict[str, Any]]] = {}
    for cluster in train_clusters:
        by_id.setdefault(cluster["cluster_id"], []).append(cluster)
    for group in by_id.values():
        if len(group) < 2:
            continue
        group.sort(key=lambda cluster: min(str(key) for key in cluster["entry_keys"]))
        for cluster in group[1:]:
            smallest = min(str(key) for key in cluster["entry_keys"])
            cluster["cluster_id"] = _cluster_id_from_signature(f"{cluster['lineup_signature']}|{smallest}")


def _train_members(results: ContestStandings, cluster: TrainCluster) -> list[Any]:
    """Return rank-ordered users in a train, selected by the cluster's own entry keys."""
    keys = set(cluster.entry_keys)
    members = [user for user in results.users if str(user.player_id) in keys]
    members.sort(
        key=lambda user: (
            user.rank is None,
            _rank_numeric(user.rank) if _rank_numeric(user.rank) is not None else 10**9,
            str(user.rank if user.rank is not None else ""),
            str(user.player_id),
        )
    )
    return members


def build_train_clusters(results: ContestStandings) -> list[dict[str, Any]]:
    """Build the sorted train clusters (users sharing points, pmr and visible lineup, above salary spent)."""
    trains = TrainFinder(results.users).get_users_above_salary_spent(SALARY_LIMIT)
    train_clusters: list[dict[str, Any]] = []
    for cluster in trains.values():
        if cluster.user_count <= 1:
            continue
        members = _train_members(results, cluster)
        signature = _lineup_signature(members[0]) if members else ""
        train_clusters.append(
            {
                "cluster_id": _cluster_id_from_signature(signature),
                "cluster_rule": "salary_remaining<=40000_and_same_points_pmr_lineup",
                "user_count": cluster.user_count,
                "rank": cluster.rank,
                "points": to_float(cluster.points),
                "pmr": to_float(cluster.pmr),
                "lineup_signature": signature,
                "entry_keys": [member.player_id for member in members],
                **_train_lineup_field(members),
            }
        )
    _make_cluster_ids_unique(train_clusters)
    train_clusters.sort(
        key=lambda item: (
            -item["user_count"],
            -(item["points"] if item["points"] is not None else -(10**9)),
            item["lineup_signature"],
        )
    )
    return train_clusters
