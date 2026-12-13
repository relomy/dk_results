"""The `players[].live_golf` and `live_cut` contracts, checked through the envelope pipeline."""

from __future__ import annotations

from typing import Any

import pytest

from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope

_LIVE_GOLF = {"as_of": "2026-10-04T11:56:30Z", "matched_by": "exact"}
_EVERY_FIELD = {
    **_LIVE_GOLF,
    "matched_by": "fuzzy",
    "dg_id": 10001,
    "dg_name": "Scheffler, Scottie",
    "position": "T63",
    "score_to_par": -7,
    "today": -2.5,
    "thru": "F",
    "tee_time": "9:55",
    "make_cut_pct": 100,
    "win_pct": 0,
    "top5_pct": 33.33,
    "top10_pct": 50.0,
    "top20_pct": 66.67,
}
_PCT_FIELDS = ("make_cut_pct", "win_pct", "top5_pct", "top10_pct", "top20_pct")
_LIVE_CUT = {
    "distribution": [{"score_to_par": -1.0, "pct": 0}, {"score_to_par": 0, "pct": 100}],
    "as_of": "2026-10-04T11:56:30Z",
}


def _build(live_golf: Any, **sections: Any) -> dict[str, Any]:
    bundle = {
        "sport": "GOLF",
        "contest": {
            "contest_id": "900",
            "name": "PGA Contest",
            "sport": "golf",
            "draftkings_sport": "GOLF",
            "start_time_utc": "2026-10-04T00:00:00Z",
            "state": "live",
            "entry_fee": 10,
            "prize_pool": 1000,
            "max_entries": 100,
        },
        "selected_contest_id": "900",
        "selection_reason": {"mode": "explicit_id"},
        "players": [{"name": "Scottie Scheffler", "live_golf": live_golf}],
        "ownership": {},
        "standings": [],
        "vip_lineups": [],
        "train_clusters": [],
        "cash_line": {},
        **sections,
    }
    return build_snapshot_v3_envelope({"GOLF": 900}, collector=lambda **_: bundle)


@pytest.mark.parametrize("live_golf", [_LIVE_GOLF, _EVERY_FIELD], ids=["required_only", "every_field"])
def test_a_declared_live_golf_object_is_emitted_as_given(live_golf) -> None:
    (player,) = _build(live_golf)["sports"]["golf"]["players"]

    assert player["live_golf"] == live_golf


@pytest.mark.parametrize(
    ("live_golf", "violation"),
    [
        (None, "live_golf: Input should be a valid dictionary"),
        ({"matched_by": "exact"}, "live_golf.as_of: Field required"),
        ({"as_of": _LIVE_GOLF["as_of"]}, "live_golf.matched_by: Field required"),
        ({**_LIVE_GOLF, "matched_by": "guess"}, "live_golf.matched_by: Input should be 'exact', 'correction' or"),
        ({**_LIVE_GOLF, "position": None}, "live_golf.position: must be omitted, never null"),
        ({**_LIVE_GOLF, "score_to_par": "-7"}, "live_golf.score_to_par: Input should be a valid number"),
        ({**_LIVE_GOLF, "today": float("nan")}, "live_golf.today: Input should be a finite number"),
        ({**_LIVE_GOLF, "dg_id": "10001"}, "live_golf.dg_id: Input should be a valid integer"),
        ({**_LIVE_GOLF, "thru": 14}, "live_golf.thru: Input should be a valid string"),
        ({**_LIVE_GOLF, "cut": 1}, "live_golf.cut: Extra inputs are not permitted"),
        *[({**_LIVE_GOLF, field: -0.01}, f"live_golf.{field}: Input should be greater than") for field in _PCT_FIELDS],
        *[({**_LIVE_GOLF, field: 100.01}, f"live_golf.{field}: Input should be less than") for field in _PCT_FIELDS],
    ],
)
def test_a_live_golf_object_outside_the_contract_fails_the_build(live_golf, violation) -> None:
    with pytest.raises(ValueError, match="Snapshot v3 validation failed: ") as excinfo:
        _build(live_golf)

    assert f"sports.golf.players[0].{violation}" in str(excinfo.value)


def test_a_declared_live_cut_is_emitted_beside_the_golf_players() -> None:
    assert _build(_LIVE_GOLF, live_cut=_LIVE_CUT)["sports"]["golf"]["live_cut"] == _LIVE_CUT


def test_a_sport_payload_without_a_cut_distribution_has_no_live_cut_key() -> None:
    assert "live_cut" not in _build(_LIVE_GOLF)["sports"]["golf"]


def _with_entry(**entry: Any) -> dict[str, Any]:
    return {**_LIVE_CUT, "distribution": [{"score_to_par": 0, "pct": 50, **entry}]}


@pytest.mark.parametrize(
    ("live_cut", "violation"),
    [
        ({**_LIVE_CUT, "distribution": []}, "live_cut.distribution: List should have at least 1 item"),
        ({"distribution": _LIVE_CUT["distribution"]}, "live_cut.as_of: Field required"),
        (_with_entry(pct=100.01), "live_cut.distribution[0].pct: Input should be less than"),
        (_with_entry(pct=-0.01), "live_cut.distribution[0].pct: Input should be greater than"),
        (_with_entry(score_to_par=float("nan")), "live_cut.distribution[0].score_to_par: Input should be a finite"),
        (_with_entry(notables="F"), "live_cut.distribution[0].notables: Extra inputs are not permitted"),
    ],
)
def test_a_live_cut_outside_the_contract_fails_the_build(live_cut, violation) -> None:
    with pytest.raises(ValueError, match="Snapshot v3 validation failed: ") as excinfo:
        _build(_LIVE_GOLF, live_cut=live_cut)

    assert f"sports.golf.{violation}" in str(excinfo.value)
