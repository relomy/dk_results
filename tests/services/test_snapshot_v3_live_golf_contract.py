"""The `players[].live_golf` contract, checked through the envelope pipeline."""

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
}


def _build(live_golf: Any) -> dict[str, Any]:
    bundle = {
        "sport": "GOLF",
        "contest": {
            "contest_id": "900",
            "name": "PGA Contest",
            "sport": "golf",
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
    ],
)
def test_a_live_golf_object_outside_the_contract_fails_the_build(live_golf, violation) -> None:
    with pytest.raises(ValueError, match="Snapshot v3 validation failed: ") as excinfo:
        _build(live_golf)

    assert f"sports.golf.players[0].{violation}" in str(excinfo.value)
