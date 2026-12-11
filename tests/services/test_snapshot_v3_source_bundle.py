"""Source-bundle metrics over hand-built standings whose lineup slots the CSV parser cannot produce.

Dict-only tests: the standings parser resolves every slot to a Player (absent ownership defaults to zero)
or a locked slot, so a slot dict without ownership never comes out of the real collector. They call
source_bundle directly; relomy/dk_results#345 and #348 replace them along with the defensive dict handling.
"""

from typing import Any

from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.lineup import Lineup
from dk_results.domain.player import Player
from dk_results.domain.sport import get_sport_choices
from dk_results.domain.user import User
from dk_results.services.snapshot_v3.source_bundle import FieldRemaining, _build_source_metrics


def test_source_metrics_keep_known_ownership_when_included_vip_slot_has_no_ownership() -> None:
    sport = get_sport_choices()["NBA"]
    alpha = Player("Alpha", "PG", "PG", 9000, "In Progress", "AAA", ownership=0.2)
    bravo = Player("Bravo", "SG", "SG", 8000, "In Progress", "AAA", ownership=0.4)
    players = {"Alpha": alpha, "Bravo": bravo}
    complete_lineup = Lineup(sport, players, "SG Bravo")
    partial_lineup = Lineup(sport, players, "PG Alpha SG Bravo")
    # A domain standings adapter can supply a slot with unavailable ownership.
    partial_slots: list[Any] = [alpha, {"player_name": "Bravo", "game_info": "In Progress"}]
    partial_lineup.lineup = partial_slots
    leader = User(1, "e1", "leader", "100", 150.0, "SG Bravo", lineupobj=complete_lineup)
    vip = User(2, "e2", "partial-vip", "100", 100.0, "PG Alpha SG Bravo", lineupobj=partial_lineup)
    standings = ContestStandings(players, [leader, vip], [vip], 1, 1, 150.0, 1, 100.0, {})

    metrics = _build_source_metrics(
        standings,
        leaderboard_payout_by_entry={},
        vip_lookup={"partial-vip"},
        vip_points_by_entry={"e2": 100.0},
        matchups={},
        scorecard_facts={},
        standings_limit=10,
    )

    assert metrics["standings"][1]["ownership_remaining_total_pct"] == 20.0
    assert metrics["field_remaining"] == FieldRemaining(pct=30.0, is_partial=True)
    assert metrics["vip_remaining_by_entry_key"] == {"e2": 20.0}
    assert metrics["vip_remaining_is_partial_by_entry_key"] == {"e2": True}
