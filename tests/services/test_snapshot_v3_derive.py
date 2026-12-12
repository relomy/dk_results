"""Derived metrics through ``build_sport_payload``: what one ``SourceBundle`` publishes under ``metrics``."""

from dataclasses import replace
from typing import Any

import pytest

from dk_results.services.snapshot_v3.builder import build_sport_payload
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.derive import derive_threat
from tests.services.conftest import live_bundle

GENERATED_AT = "2026-10-04T12:00:00Z"

_VIP_1 = {"vip_entry_key": "v1", "entry_key": "e1", "display_name": "Vip 1", "rank": 55, "points": 251.5}
_VIP_2 = {"vip_entry_key": "v2", "entry_key": "e2", "display_name": "Vip 2", "rank": 45, "points": None}


def _cash_bundle() -> SourceBundle:
    return live_bundle(cash_rank=60, cash_points=250.0, vip_lineups=[_VIP_1])


def _threat_bundle(*rows: dict[str, Any], **overrides: Any) -> SourceBundle:
    return live_bundle(top_remaining_players=list(rows), **overrides)


def _top_row(key: str, name: str, ownership_pct: float) -> dict[str, Any]:
    return {"player_key": key, "player_name": name, "ownership_remaining_pct": ownership_pct}


def _contest(bundle: SourceBundle) -> dict[str, Any]:
    return build_sport_payload(bundle, GENERATED_AT)["contests"][0]


def _top_swing_players(bundle: SourceBundle) -> list[dict[str, Any]]:
    metrics = _contest(bundle)["metrics"]
    assert set(metrics) == {"threat", "updated_at"}
    assert set(metrics["threat"]) == {"top_swing_players"}
    return metrics["threat"]["top_swing_players"]


def test_distance_to_cash_emits_rows_only_when_points_delta_available() -> None:
    contest = _contest(replace(_cash_bundle(), vip_lineups=[_VIP_1, _VIP_2]))

    assert contest["metrics"] == {
        "distance_to_cash": {
            "cutoff_points": 250.0,
            "per_vip": [
                {
                    "vip_entry_key": "v1",
                    "entry_key": "e1",
                    "display_name": "Vip 1",
                    "points_delta": 1.5,
                    "rank_delta": 5,
                }
            ],
        },
        "updated_at": GENERATED_AT,
    }


def test_distance_to_cash_is_omitted_without_a_cash_line() -> None:
    assert "metrics" not in _contest(replace(_cash_bundle(), cash_rank=None, cash_points=None))


def test_distance_to_cash_is_omitted_without_vip_lineups() -> None:
    assert "metrics" not in _contest(replace(_cash_bundle(), vip_lineups=()))


def test_distance_to_cash_omits_rank_delta_when_rank_cutoff_missing() -> None:
    contest = _contest(replace(_cash_bundle(), cash_rank=None))

    assert contest["metrics"]["distance_to_cash"] == {
        "cutoff_points": 250.0,
        "per_vip": [
            {"vip_entry_key": "v1", "entry_key": "e1", "display_name": "Vip 1", "points_delta": 1.5},
        ],
    }


def test_threat_reads_the_top_remaining_players() -> None:
    bundle = _threat_bundle(_top_row("nba:1", "Player A", 80.0))

    assert _top_swing_players(bundle) == [
        {"player_key": "nba:1", "player_name": "Player A", "vip_count": 0, "ownership_remaining_pct": 80.0}
    ]


def test_threat_accepts_rows_without_ownership_remaining_pct() -> None:
    bundle = _threat_bundle({"player_key": "nba:1", "player_name": "Player A"})

    assert _top_swing_players(bundle) == [{"player_key": "nba:1", "player_name": "Player A", "vip_count": 0}]


def test_threat_vip_count_joins_on_player_key_only() -> None:
    bundle = _threat_bundle(
        _top_row("nba:1", "Player A", 80.0),
        vip_lineups=[
            {
                "lineup": [
                    {"player_key": "nba:1", "player_name": "Other Name"},
                ]
            },
            {
                "lineup": [
                    {"player_key": "nba:2", "player_name": "Player A"},
                ]
            },
            {
                "players_live": [
                    {"player_key": "nba:1", "player_name": "unrevealed", "is_locked": True},
                ]
            },
        ],
    )

    assert _top_swing_players(bundle) == [
        {"player_key": "nba:1", "player_name": "Player A", "vip_count": 1, "ownership_remaining_pct": 80.0}
    ]


def test_threat_drops_rows_without_player_key() -> None:
    bundle = _threat_bundle(
        {"player_name": "Player A", "ownership_remaining_pct": 80.0},
        vip_lineups=[
            {"players_live": [{"player_name": "Player A"}]},
            {"players": [{"name": "Player A"}]},
        ],
    )

    assert "metrics" not in _contest(bundle)


def test_threat_rejects_duplicate_player_key_rows() -> None:
    bundle = _threat_bundle(_top_row("nba:1", "Player A", 80.0), _top_row("nba:1", "Player A Dup", 70.0))

    with pytest.raises(ValueError, match="duplicate player_key"):
        build_sport_payload(bundle, GENERATED_AT)


def test_threat_sort_is_deterministic_for_ties() -> None:
    bundle = _threat_bundle(_top_row("nba:2", "B", 80.0), _top_row("nba:1", "A", 80.0))

    assert [row["player_key"] for row in _top_swing_players(bundle)] == ["nba:1", "nba:2"]


# Dict-only tests: SourceBundle cannot express these inputs, so they call derive directly.
# relomy/dk_results#348 deletes them together with the defensive dict handling.


def test_threat_returns_none_when_no_top_source_list_present() -> None:
    raw = {"ownership": {}, "vip_lineups": []}

    assert derive_threat(raw) is None


def test_threat_uses_player_level_source_only() -> None:
    raw = {
        "players": [{"game_status": "In Progress"}],
        "ownership": {
            "watchlist_entries": [
                {"display_name": "user-a", "ownership_remaining_pct": 120.0},
                {"display_name": "user-b", "ownership_remaining_pct": 110.0},
            ],
            "non_cashing_top_remaining_players": [
                {"player_key": "nba:1", "player_name": "Player A", "ownership_remaining_pct": 80.0},
                {"player_key": "nba:2", "player_name": "Player B", "ownership_remaining_pct": 70.0},
            ],
        },
        "vip_lineups": [],
    }

    threat = derive_threat(raw)

    assert threat is not None
    assert [row["player_name"] for row in threat["top_swing_players"]] == ["Player A", "Player B"]
