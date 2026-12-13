"""``build_sport_payload``: one ``SourceBundle`` to its sport payload."""

from dataclasses import replace
from typing import Any

from dk_results.services.snapshot_v3.builder import build_sport_payload
from dk_results.services.snapshot_v3.bundle import SourceBundle
from tests.services.conftest import live_bundle

GENERATED_AT = "2026-02-25T10:11:12Z"

_PLAYER = {"name": "A", "player_key": "nba:a", "game_status": "In Progress"}
_VIP = {"vip_entry_key": "v1", "entry_key": "e1", "rank": 55, "points": 253.75}
_SELECTION_REASON = {"mode": "explicit_id", "criteria": {"contest_id": "188080404"}}


def _bundle() -> SourceBundle:
    return live_bundle(
        contest_id="188080404",
        name="NBA Single Entry $10 Double Up",
        start_time="2026-02-15T01:00:00Z",
        prize_pool_cents=200000,
        max_entries=229,
        selection_reason=_SELECTION_REASON,
        players=[_PLAYER],
        standings=[{"entry_key": "e1"}],
        vip_lineups=[_VIP],
        top_remaining_players=[{"player_key": "nba:a", "player_name": "A"}],
        avg_salary_per_player_remaining=6158.0,
        cash_rank=60,
        cash_points=250.5,
    )


def _build_contest(bundle: SourceBundle) -> dict[str, Any]:
    return build_sport_payload(bundle, GENERATED_AT)["contests"][0]


def test_builder_creates_single_contest_sport_payload_with_required_fields() -> None:
    payload = build_sport_payload(_bundle(), GENERATED_AT)

    assert payload == {
        "draftkings_sport": "NBA",
        "status": "ok",
        "updated_at": GENERATED_AT,
        "players": [_PLAYER],
        "primary_contest": {
            "contest_id": "188080404",
            "contest_key": "nba:188080404",
            "selection_reason": _SELECTION_REASON,
            "selected_at": GENERATED_AT,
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
                "currency": "USD",
                "max_entries": 229,
                "max_entries_per_user": 1,
                "standings": [{"entry_key": "e1"}],
                "vip_lineups": [_VIP],
                "train_clusters": [],
                "entry_fee_cents": 1000,
                "prize_pool_cents": 200000,
                "live_metrics": {
                    "cash_line": {"cutoff_type": "rank", "rank_cutoff": 60, "points_cutoff": 250.5},
                    "avg_salary_per_player_remaining": 6158.0,
                    "updated_at": GENERATED_AT,
                },
                "metrics": {
                    "distance_to_cash": {
                        "cutoff_points": 250.5,
                        "per_vip": [{"vip_entry_key": "v1", "entry_key": "e1", "points_delta": 3.25, "rank_delta": 5}],
                    },
                    "threat": {"top_swing_players": [{"player_key": "nba:a", "player_name": "A", "vip_count": 0}]},
                    "updated_at": GENERATED_AT,
                },
            }
        ],
    }


def test_builder_places_live_metrics_and_metrics_and_omits_unavailable_sections() -> None:
    # A VIP without points has no distance to cash.
    contest = _build_contest(replace(_bundle(), vip_lineups=[{"entry_key": "e1"}]))

    assert contest["live_metrics"] == {
        "cash_line": {"cutoff_type": "rank", "rank_cutoff": 60, "points_cutoff": 250.5},
        "avg_salary_per_player_remaining": 6158.0,
        "updated_at": GENERATED_AT,
    }
    assert contest["metrics"] == {
        "threat": {"top_swing_players": [{"player_key": "nba:a", "player_name": "A", "vip_count": 0}]},
        "updated_at": GENERATED_AT,
    }

    contest_without_metrics = _build_contest(
        replace(
            _bundle(),
            vip_lineups=(),
            top_remaining_players=(),
            avg_salary_per_player_remaining=None,
            cash_rank=None,
            cash_points=None,
        )
    )
    assert "live_metrics" not in contest_without_metrics
    assert "metrics" not in contest_without_metrics


def test_builder_copies_completed_at_when_the_bundle_has_it() -> None:
    bundle = replace(_bundle(), state="completed", completed_at="2026-02-25T09:30:00Z")

    assert _build_contest(bundle)["completed_at"] == "2026-02-25T09:30:00Z"


def test_builder_omits_completed_at_when_the_bundle_lacks_it() -> None:
    assert "completed_at" not in _build_contest(_bundle())


def test_builder_publishes_the_bundles_draftkings_sport_even_when_the_name_differs() -> None:
    bundle = replace(_bundle(), sport="pgashowdown", draftkings_sport="GOLF")

    assert build_sport_payload(bundle, GENERATED_AT)["draftkings_sport"] == "GOLF"
