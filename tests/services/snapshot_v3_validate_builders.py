"""A contract-valid envelope and the edits the rule tests make to it."""

from copy import deepcopy
from typing import Any

from dk_results.services.snapshot_v3.models.envelope import contract_violations

STAMP = "2026-02-25T10:00:00Z"
SPORT = "sports.nba"
CONTEST = "sports.nba.contests.0"
METRICS = f"{CONTEST}.metrics"
GONE = object()


def _valid_envelope() -> dict:
    return {
        "schema_version": 3,
        "snapshot_at": STAMP,
        "generated_at": STAMP,
        "producer_commit": None,
        "presence_warnings": [],
        "sports": {
            "nba": {
                "draftkings_sport": "NBA",
                "status": "ok",
                "updated_at": STAMP,
                "players": [{"name": "A", "player_key": "nba:1"}],
                "primary_contest": {
                    "contest_id": "188080404",
                    "contest_key": "nba:188080404",
                    "selection_reason": {"mode": "explicit_id"},
                    "selected_at": STAMP,
                },
                "contests": [
                    {
                        "contest_id": "188080404",
                        "contest_key": "nba:188080404",
                        "name": "NBA Single Entry $10 Double Up",
                        "sport": "nba",
                        "contest_type": "classic",
                        "start_time": "2026-02-15T01:00:00Z",
                        "state": "live",
                        "entry_fee_cents": 1000,
                        "prize_pool_cents": 200000,
                        "currency": "USD",
                        "max_entries": 229,
                        "max_entries_per_user": None,
                        "standings": [{"entry_key": "e1", "contest_id": "188080404"}],
                        "vip_lineups": [{"display_name": "vip1"}],
                        "train_clusters": [{"cluster_key": "c1", "contest_id": "188080404"}],
                        "metrics": {
                            "updated_at": STAMP,
                            "distance_to_cash": {"per_vip": [{"vip_entry_key": "v1", "points_delta": 1.5}]},
                            "threat": {
                                "top_swing_players": [
                                    {
                                        "player_key": "nba:1",
                                        "player_name": "Player A",
                                        "vip_count": 1,
                                        "ownership_remaining_pct": 80.0,
                                    }
                                ]
                            },
                        },
                    }
                ],
            }
        },
    }


def _step(node: Any, key: str) -> Any:
    return node[int(key)] if isinstance(node, list) else node[key]


def edited(edits: dict[str, Any]) -> dict:
    """The valid envelope with each dotted path (digits index lists) set to a value, or removed for `GONE`."""
    payload = _valid_envelope()
    for dotted, value in edits.items():
        *parents, leaf = dotted.split(".")
        node: Any = payload
        for part in parents:
            node = _step(node, part)
        key: Any = int(leaf) if isinstance(node, list) else leaf
        if value is GONE:
            del node[key]
        else:
            node[key] = deepcopy(value)
    return payload


def faulty_paths(edits: dict[str, Any]) -> set[str]:
    """The path of every violation the contract reports for the edited envelope."""
    return {violation.split(": ", 1)[0] for violation in contract_violations(edited(edits))}
