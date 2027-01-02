"""Pick the fewest non-VIP entries whose lineups reach the players no VIP holds."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.game_status import is_locked_slot

MIN_OWNERSHIP = 0.01


def _visible_names(user: Any) -> Iterable[str]:
    lineup = user.lineupobj.lineup if user.lineupobj is not None else []
    return (slot.name for slot in lineup if not is_locked_slot(slot))


def names_one_player(standings: ContestStandings, name: str) -> bool:
    """False for a name two players share, whose line could not be placed.

    The salary file lists one player once, or twice (Captain and UTIL/FLEX) in a contest with a Captain slot.
    """
    listings = standings.slot_listings
    return len(listings.draftable_ids(name)) <= (2 if listings.has_captain_slot else 1)


def _targets(standings: ContestStandings, have: frozenset[str]) -> dict[str, float]:
    """Ownership of each player at least 1% owned whom no VIP holds and who is not in ``have``."""
    held = {name for vip in standings.vip_list for name in _visible_names(vip)} | have
    return {
        name: player.ownership
        for name, player in standings.players.items()
        if player.ownership >= MIN_OWNERSHIP and name not in held and names_one_player(standings, name)
    }


def _targets_held(user: Any, targets: dict[str, float]) -> frozenset[str]:
    return frozenset(name for name in _visible_names(user) if name in targets)


def _candidates(standings: ContestStandings, targets: dict[str, float]) -> dict[frozenset[str], str]:
    """The targets each distinct non-VIP lineup holds, with the lowest entry key holding that set."""
    vip_keys = {str(vip.player_id) for vip in standings.vip_list}
    found: dict[frozenset[str], str] = {}
    for user in standings.users:
        key = str(user.player_id or "")
        names = _targets_held(user, targets)
        if key and key not in vip_keys and names and (names not in found or key < found[names]):
            found[names] = key
    return found


def _greedy(candidates: dict[frozenset[str], str], targets: dict[str, float], *, most_owned_first: bool) -> list[str]:
    """Entries picked one at a time until every reachable target is covered.

    Each pick covers the most uncovered players. ``most_owned_first`` instead requires the most-owned uncovered
    player and then maximizes covered ownership, so a capped pick list keeps the most-owned players.
    """
    uncovered = set().union(*candidates) if candidates else set()
    picked: list[str] = []
    while uncovered:
        if most_owned_first:
            top = max(uncovered, key=lambda name: (targets[name], name))
            pool = [names for names in candidates if top in names]
        else:
            pool = list(candidates)

        def gain(names: frozenset[str], wanted: set[str] = uncovered) -> tuple[float, float]:
            new = names & wanted
            owned = sum(targets[name] for name in new)
            return (owned, len(new)) if most_owned_first else (len(new), owned)

        best = max(sorted(pool, key=candidates.__getitem__), key=gain)
        picked.append(candidates[best])
        uncovered -= best
    return picked


def pick_extra_entries(standings: ContestStandings, *, cap: int, have: frozenset[str] = frozenset()) -> list[str]:
    """At most ``cap`` entry keys that cover the visible players at least 1% owned whom no VIP holds.

    ``have`` names players whose line is already held.
    """
    targets = _targets(standings, have)
    candidates = _candidates(standings, targets)
    picked = _greedy(candidates, targets, most_owned_first=False)
    if len(picked) <= cap:
        return picked
    return _greedy(candidates, targets, most_owned_first=True)[:cap]
