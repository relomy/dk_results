"""Field remaining and VIP-vs-field leverage through the snapshot envelope pipeline.

A fake collector returns a typed bundle; the real builder and validator
run, and assertions read the emitted ``metrics.threat`` the way the dashboard does.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope
from tests.services.conftest import live_bundle

GENERATED_AT = "2026-10-04T12:00:00Z"


def _player(name: str, status: str) -> dict[str, Any]:
    return {
        "name": name,
        "player_key": f"x:{name.lower()}",
        "position": "UTIL",
        "salary": 5000,
        "team": "AAA",
        "game_status": status,
        "ownership_pct": 10.0,
    }


def _vip(entry_key: str, name: str) -> dict[str, Any]:
    return {"vip_entry_key": f"vip-{entry_key}", "entry_key": entry_key, "display_name": name}


def _bundle(sport: str = "NBA", **overrides: Any) -> SourceBundle:
    players = [_player("A", "In Progress"), _player("B", "LAL@BOS 07:30PM ET")]
    return replace(live_bundle(sport=sport.lower(), players=players), **overrides)


def _threat(bundle: SourceBundle) -> dict[str, Any]:
    contest = _envelope(bundle)["sports"][bundle.sport]["contests"][0]
    return contest.get("metrics", {}).get("threat", {})


def _field_bundle(
    sport: str = "NBA", *, field_pct: float = 41.236, partial: bool = False, **overrides: Any
) -> SourceBundle:
    return _bundle(sport, field_remaining_pct=field_pct, field_remaining_is_partial=partial, **overrides)


class TestFieldRemaining:
    def test_live_contest_with_zero_vips_emits_field_fields_and_no_leverage(self) -> None:
        bundle = _field_bundle()
        assert bundle.vip_lineups == ()

        threat = _threat(bundle)

        assert threat == {
            "leverage_semantics": "positive=unique",
            "field_remaining_scope": "contest_field",
            "field_remaining_source": "contest_standings_mean",
            "field_remaining_pct": 41.24,
            "field_remaining_is_partial": False,
        }

    def test_sport_without_swing_players_still_emits_threat(self) -> None:
        bundle = _field_bundle("MLB", top_remaining_players=[])

        threat = _threat(bundle)

        assert threat["field_remaining_pct"] == 41.24
        assert "top_swing_players" not in threat

    def test_swing_players_and_field_remaining_share_one_threat(self) -> None:
        top = [{"player_name": "A", "player_key": "x:a", "ownership_remaining_pct": 62.5}]
        bundle = _field_bundle(top_remaining_players=top)

        threat = _threat(bundle)

        assert [row["player_key"] for row in threat["top_swing_players"]] == ["x:a"]
        assert threat["field_remaining_pct"] == 41.24

    @pytest.mark.parametrize("partial", [True, False])
    def test_partial_flag_is_emitted_next_to_field_remaining(self, partial: bool) -> None:
        threat = _threat(_field_bundle(partial=partial))

        assert threat["field_remaining_is_partial"] is partial

    def test_omitted_for_golf_like_pool_without_game_status(self) -> None:
        players = [_player("A", "Masters Tournament"), _player("B", "Masters Tournament")]
        remaining = {"e1": 30.0}
        bundle = _field_bundle(
            "GOLF", players=players, vip_remaining_by_entry_key=remaining, vip_lineups=[_vip("e1", "Alice")]
        )

        assert _threat(bundle) == {}

    def test_no_status_pool_omits_swing_players_and_field_fields(self) -> None:
        top = [{"player_name": "A", "player_key": "x:a", "ownership_remaining_pct": 62.5}]
        bundle = _field_bundle("GOLF", players=[_player("A", "Masters Tournament")], top_remaining_players=top)

        threat = _threat(bundle)

        assert threat == {}

    def test_omitted_when_collector_could_not_compute_field_remaining(self) -> None:
        bundle = _bundle(
            field_remaining_pct=None,
            field_remaining_is_partial=True,
            vip_remaining_by_entry_key={"e1": 30.0},
            vip_lineups=[_vip("e1", "Alice")],
        )

        assert _threat(bundle) == {}


class TestVipVsFieldLeverage:
    def test_vip_partial_flag_uses_own_standings_completeness(self) -> None:
        locked = {"slot": "UTIL", "player_name": "LOCKED 🔒", "is_locked": True}
        bundle = _field_bundle(
            field_pct=40.0,
            partial=True,
            vip_remaining_by_entry_key={"e1": 25.5, "e2": 55.0},
            vip_remaining_is_partial_by_entry_key={"e1": True, "e2": False},
            vip_lineups=[_vip("e1", "Alice"), {**_vip("e2", "Bob"), "players_live": [locked]}],
        )

        rows = _threat(bundle)["vip_vs_field_leverage"]

        assert [(row["entry_key"], row["is_partial"]) for row in rows] == [("e1", True), ("e2", False)]

    def test_row_per_matched_vip_with_signed_delta(self) -> None:
        vips = [_vip("e1", "Alice"), _vip("e2", "Bob")]
        bundle = _field_bundle(field_pct=40.0, vip_remaining_by_entry_key={"e1": 25.5, "e2": 55.0}, vip_lineups=vips)

        rows = _threat(bundle)["vip_vs_field_leverage"]

        assert rows == [
            {
                "vip_entry_key": "vip-e1",
                "entry_key": "e1",
                "display_name": "Alice",
                "vip_remaining_pct": 25.5,
                "field_remaining_pct": 40.0,
                "uniqueness_delta_pct": 14.5,
                "is_partial": False,
            },
            {
                "vip_entry_key": "vip-e2",
                "entry_key": "e2",
                "display_name": "Bob",
                "vip_remaining_pct": 55.0,
                "field_remaining_pct": 40.0,
                "uniqueness_delta_pct": -15.0,
                "is_partial": False,
            },
        ]

    def test_vip_outside_the_truncated_standings_still_gets_a_row(self) -> None:
        bundle = _field_bundle(
            field_pct=40.0,
            standings=[{"rank": 1, "entry_key": "top", "username": "top", "is_vip": False}],
            vip_remaining_by_entry_key={"deep": 22.0},
            vip_lineups=[_vip("deep", "Deep Alice")],
        )

        rows = _threat(bundle)["vip_vs_field_leverage"]

        assert [(row["entry_key"], row["uniqueness_delta_pct"]) for row in rows] == [("deep", 18.0)]

    def test_vip_without_standings_row_is_absent(self) -> None:
        vips = [_vip("e1", "Alice"), _vip("e9", "Ghost")]
        bundle = _field_bundle(field_pct=40.0, vip_remaining_by_entry_key={"e1": 25.0}, vip_lineups=vips)

        rows = _threat(bundle)["vip_vs_field_leverage"]

        assert [row["entry_key"] for row in rows] == ["e1"]

    def test_vip_whose_standings_row_has_no_remaining_is_absent(self) -> None:
        bundle = _field_bundle(field_pct=40.0, vip_lineups=[_vip("e1", "Alice")])

        assert "vip_vs_field_leverage" not in _threat(bundle)

    def test_no_matched_vip_omits_leverage_key(self) -> None:
        bundle = _field_bundle(field_pct=40.0, vip_lineups=[_vip("e9", "Ghost")])

        threat = _threat(bundle)

        assert "vip_vs_field_leverage" not in threat
        assert threat["field_remaining_pct"] == 40.0

    def test_delta_uses_rounded_values_the_dashboard_sees(self) -> None:
        vips = [_vip("e1", "Alice")]
        bundle = _field_bundle(field_pct=40.004, vip_remaining_by_entry_key={"e1": 25.006}, vip_lineups=vips)

        row = _threat(bundle)["vip_vs_field_leverage"][0]

        assert (row["vip_remaining_pct"], row["field_remaining_pct"], row["uniqueness_delta_pct"]) == (
            25.01,
            40.0,
            14.99,
        )

    def test_omitted_for_golf_like_pool_without_game_status(self) -> None:
        bundle = _field_bundle(
            "GOLF",
            field_pct=40.0,
            players=[_player("A", "Masters Tournament")],
            vip_remaining_by_entry_key={"e1": 25.0},
            vip_lineups=[_vip("e1", "Alice")],
        )

        assert "vip_vs_field_leverage" not in _threat(bundle)


class TestValidatorCoversNewFields:
    @pytest.mark.parametrize("value", [None, 0, 1, "true", [], {}])
    def test_rejects_malformed_leverage_partial_flag(self, value: Any) -> None:
        from dk_results.services.snapshot_v3.validate import validate_v3_envelope

        bundle = _field_bundle(vip_remaining_by_entry_key={"e1": 25.0}, vip_lineups=[_vip("e1", "Alice")])
        envelope = _envelope(bundle)
        row = envelope["sports"]["nba"]["contests"][0]["metrics"]["threat"]["vip_vs_field_leverage"][0]
        row["is_partial"] = value

        assert any("vip_vs_field_leverage[0].is_partial has invalid type" in v for v in validate_v3_envelope(envelope))

    def test_rejects_missing_leverage_partial_flag(self) -> None:
        from dk_results.services.snapshot_v3.validate import validate_v3_envelope

        bundle = _field_bundle(vip_remaining_by_entry_key={"e1": 25.0}, vip_lineups=[_vip("e1", "Alice")])
        envelope = _envelope(bundle)
        row = envelope["sports"]["nba"]["contests"][0]["metrics"]["threat"]["vip_vs_field_leverage"][0]
        del row["is_partial"]

        assert any("vip_vs_field_leverage[0].is_partial is required" in v for v in validate_v3_envelope(envelope))

    @pytest.mark.parametrize(
        ("mutation", "expected"),
        [
            ({"field_remaining_pct": "41"}, "threat.field_remaining_pct has invalid type"),
            ({"field_remaining_is_partial": "no"}, "threat.field_remaining_is_partial has invalid type"),
            ({"field_remaining_scope": "watchlist"}, "threat.field_remaining_scope has invalid value"),
            ({"field_remaining_source": "other"}, "threat.field_remaining_source has invalid value"),
            ({"leverage_semantics": "negative=unique"}, "threat.leverage_semantics has invalid value"),
        ],
    )
    def test_rejects_malformed_field_fields(self, mutation: dict[str, Any], expected: str) -> None:
        from dk_results.services.snapshot_v3.validate import validate_v3_envelope

        envelope = _envelope(_field_bundle())
        envelope["sports"]["nba"]["contests"][0]["metrics"]["threat"].update(mutation)

        violations = validate_v3_envelope(envelope)

        assert any(expected in v for v in violations), violations

    def test_rejects_field_remaining_without_partial_flag(self) -> None:
        from dk_results.services.snapshot_v3.validate import validate_v3_envelope

        envelope = _envelope(_field_bundle())
        del envelope["sports"]["nba"]["contests"][0]["metrics"]["threat"]["field_remaining_is_partial"]

        assert any("field_remaining_is_partial is required" in v for v in validate_v3_envelope(envelope))

    @pytest.mark.parametrize(
        ("field", "value", "expected"),
        [
            ("vip_entry_key", "", "vip_entry_key is required"),
            ("entry_key", None, "entry_key is required"),
            ("display_name", None, "display_name is required"),
            ("vip_remaining_pct", "x", "vip_remaining_pct has invalid type"),
            ("field_remaining_pct", None, "field_remaining_pct has invalid type"),
            ("uniqueness_delta_pct", float("nan"), "uniqueness_delta_pct has invalid type"),
        ],
    )
    def test_rejects_malformed_leverage_rows(self, field: str, value: Any, expected: str) -> None:
        from dk_results.services.snapshot_v3.validate import validate_v3_envelope

        vips = [_vip("e1", "Alice")]
        bundle = _field_bundle(field_pct=40.0, vip_remaining_by_entry_key={"e1": 25.0}, vip_lineups=vips)
        envelope = _envelope(bundle)
        rows = envelope["sports"]["nba"]["contests"][0]["metrics"]["threat"]["vip_vs_field_leverage"]
        rows[0][field] = value

        violations = validate_v3_envelope(envelope)

        assert any(f"vip_vs_field_leverage[0].{expected}" in v for v in violations), violations

    def test_rejects_leverage_that_is_not_a_list(self) -> None:
        from dk_results.services.snapshot_v3.validate import validate_v3_envelope

        envelope = _envelope(_field_bundle())
        envelope["sports"]["nba"]["contests"][0]["metrics"]["threat"]["vip_vs_field_leverage"] = {}

        assert any("vip_vs_field_leverage has invalid type" in v for v in validate_v3_envelope(envelope))


def _envelope(bundle: SourceBundle) -> dict[str, Any]:
    return build_snapshot_v3_envelope(
        {bundle.sport.upper(): 900},
        generated_at=GENERATED_AT,
        collector=lambda **_: bundle,
    )
