"""``SourceBundle`` through the pipeline's ``collector=`` seam: required identity, empty defaults, published payload."""

from dataclasses import fields, replace
from typing import Any

import pytest

from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope
from tests.services.conftest import live_bundle

_GENERATED_AT = "2026-10-04T12:00:00Z"
_IDENTITY = (
    "sport",
    "draftkings_sport",
    "contest_id",
    "name",
    "state",
    "start_time",
    "entry_fee_cents",
    "prize_pool_cents",
    "max_entries",
    "max_entries_per_user",
    "selection_reason",
)


def _payload(bundle: SourceBundle) -> dict[str, Any]:
    envelope = build_snapshot_v3_envelope(
        {bundle.sport.upper(): int(bundle.contest_id)}, generated_at=_GENERATED_AT, collector=lambda **_: bundle
    )
    return envelope["sports"][bundle.sport]


@pytest.mark.parametrize("missing", _IDENTITY)
def test_a_bundle_cannot_be_built_without_a_contest_identity_field(missing) -> None:
    identity = {name: getattr(live_bundle(), name) for name in _IDENTITY if name != missing}

    with pytest.raises(TypeError, match=f"required keyword-only argument: '{missing}'"):
        SourceBundle(**identity)


def test_every_section_of_a_bundle_defaults_to_an_empty_value_that_cannot_be_mutated() -> None:
    bundle = SourceBundle(**{name: getattr(live_bundle(), name) for name in _IDENTITY})

    optional = {field.name: getattr(bundle, field.name) for field in fields(bundle) if field.name not in _IDENTITY}
    assert optional == {
        "completed_at": None,
        "positions_paid": None,
        "cash_rank": None,
        "cash_points": None,
        "players": (),
        "standings": (),
        "vip_lineups": (),
        "train_clusters": (),
        "watchlist_entries": (),
        "top_remaining_players": (),
        "field_remaining_pct": None,
        "field_remaining_is_partial": False,
        "vip_remaining_by_entry_key": {},
        "vip_remaining_is_partial_by_entry_key": {},
        "avg_salary_per_player_remaining": None,
        "non_cashing_user_count": None,
        "non_cashing_avg_pmr": None,
        "games": (),
        "live_cut": None,
    }
    for name in ("vip_remaining_by_entry_key", "vip_remaining_is_partial_by_entry_key"):
        with pytest.raises(TypeError, match="does not support item assignment"):
            getattr(bundle, name)["e1"] = 1
    with pytest.raises(AttributeError, match="cannot assign to field 'sport'"):
        bundle.sport = "mlb"  # ty: ignore[invalid-assignment]


def test_a_bundle_with_an_empty_draftkings_sport_fails_validation() -> None:
    with pytest.raises(ValueError, match="draftkings_sport: String should have at least 1 character"):
        _payload(live_bundle(draftkings_sport=""))


def test_a_live_bundle_publishes_the_contest_and_no_optional_section() -> None:
    payload = _payload(live_bundle())

    assert payload["primary_contest"] == {
        "contest_id": "900",
        "contest_key": "nba:900",
        "selection_reason": {"mode": "explicit_id", "criteria": {"contest_id": "900"}},
        "selected_at": _GENERATED_AT,
    }
    assert payload["players"] == list(live_bundle().players)
    assert "live_cut" not in payload
    assert payload["contests"] == [
        {
            "contest_id": "900",
            "contest_key": "nba:900",
            "name": "NBA Contest",
            "sport": "nba",
            "contest_type": "classic",
            "start_time": "2026-10-04T00:00:00Z",
            "state": "live",
            "currency": "USD",
            "max_entries": 100,
            "max_entries_per_user": 1,
            "entry_fee_cents": 1000,
            "prize_pool_cents": 100000,
            "standings": [],
            "vip_lineups": [],
            "train_clusters": [],
        }
    ]


_STANDING = {
    "rank": 1,
    "entry_key": "e1",
    "username": "vip",
    "pmr": 48.0,
    "points": 120.5,
    "payout_cents": 2000,
    "is_cashing": True,
    "ownership_remaining_total_pct": 40.0,
    "remaining_salary": 500,
    "is_vip": True,
}
_VIP_LINEUP = {
    "display_name": "vip",
    "entry_key": "e1",
    "vip_entry_key": "e1",
    "rank": 1,
    "points": 120.5,
    "pmr": 48.0,
    "players_live": [{"slot": "PG", "player_name": "A", "player_key": "nba:a", "salary": 9000, "is_live": True}],
}
_WATCHLIST_ENTRY = {
    "entry_key": "e1",
    "display_name": "vip",
    "ownership_remaining_pct": 40.0,
    "current_rank": 1,
    "current_points": 120.5,
    "pmr": 48.0,
}
_CLUSTER = {
    "cluster_id": "c1",
    "cluster_rule": "salary_remaining<=40000_and_same_points_pmr_lineup",
    "user_count": 2,
    "rank": 1,
    "points": 120.5,
    "pmr": 48.0,
    "lineup_signature": "A|B",
    "entry_keys": ["e1", "e2"],
}


def _full_bundle() -> SourceBundle:
    """A completed contest with every optional section filled, one VIP holding one player."""
    return live_bundle(
        state="completed",
        completed_at="2026-10-05T04:12:30Z",
        positions_paid=10,
        cash_rank=10,
        cash_points=100.0,
        standings=[_STANDING],
        vip_lineups=[_VIP_LINEUP],
        train_clusters=[_CLUSTER],
        watchlist_entries=[_WATCHLIST_ENTRY],
        top_remaining_players=[{"player_name": "A", "player_key": "nba:a", "ownership_remaining_pct": 75.0}],
        field_remaining_pct=50.0,
        field_remaining_is_partial=True,
        vip_remaining_by_entry_key={"e1": 40.0},
        vip_remaining_is_partial_by_entry_key={"e1": True},
        avg_salary_per_player_remaining=6543.219,
        non_cashing_user_count=40,
        non_cashing_avg_pmr=12.345,
    )


def test_each_section_of_a_bundle_reaches_the_contest() -> None:
    contest = _payload(_full_bundle())["contests"][0]

    assert (contest["completed_at"], contest["positions_paid"]) == ("2026-10-05T04:12:30Z", 10)
    assert contest["standings"] == [_STANDING]
    assert contest["vip_lineups"] == [_VIP_LINEUP]
    assert contest["train_clusters"] == [_CLUSTER]
    assert contest["ownership_watchlist"] == {"entries": [_WATCHLIST_ENTRY], "ownership_remaining_total_pct": 50.0}
    assert contest["live_metrics"] == {
        "cash_line": {"cutoff_type": "rank", "rank_cutoff": 10, "points_cutoff": 100.0},
        "avg_salary_per_player_remaining": 6543.22,
        "updated_at": _GENERATED_AT,
    }


def test_the_bundles_figures_reach_the_derived_metrics() -> None:
    metrics = _payload(_full_bundle())["contests"][0]["metrics"]

    assert metrics["non_cashing"] == {
        "users_not_cashing": 40,
        "avg_pmr_remaining": 12.35,
        "top_remaining_players": [{"player_name": "A", "ownership_remaining_pct": 75.0}],
    }
    assert metrics["distance_to_cash"]["per_vip"] == [
        {"vip_entry_key": "e1", "entry_key": "e1", "display_name": "vip", "points_delta": 20.5, "rank_delta": 9}
    ]
    threat = metrics["threat"]
    assert threat["top_swing_players"] == [
        {"player_key": "nba:a", "player_name": "A", "vip_count": 1, "ownership_remaining_pct": 75.0}
    ]
    assert (threat["field_remaining_pct"], threat["field_remaining_is_partial"]) == (50.0, True)
    (leverage,) = threat["vip_vs_field_leverage"]
    assert (leverage["vip_remaining_pct"], leverage["uniqueness_delta_pct"], leverage["is_partial"]) == (
        40.0,
        10.0,
        True,
    )


def test_a_golf_bundles_cut_distribution_reaches_the_payload() -> None:
    live_cut = {"distribution": [{"score_to_par": -2.0, "pct": 100.0}], "as_of": "2026-10-04T11:56:30Z"}
    bundle = replace(live_bundle(), sport="golf", players=[], live_cut=live_cut)

    assert _payload(bundle)["live_cut"] == live_cut


@pytest.mark.parametrize(
    "sport", ["nfl", "nflshowdown", "nflafternoon", "nflearly", "cfb", "nba", "nbashowdown", "mlb"]
)
def test_every_tally_sport_publishes_top_remaining_and_swing_players(sport: str) -> None:
    bundle = replace(_full_bundle(), sport=sport)

    metrics = _payload(bundle)["contests"][0]["metrics"]

    assert metrics["non_cashing"]["top_remaining_players"] == [{"player_name": "A", "ownership_remaining_pct": 75.0}]
    assert [row["player_key"] for row in metrics["threat"]["top_swing_players"]] == ["nba:a"]
