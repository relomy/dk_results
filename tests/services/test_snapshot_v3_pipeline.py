from dataclasses import replace
from typing import Any

import pytest

from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope
from tests.services.conftest import live_bundle
from tests.services.snapshot_scenarios import PRODUCER_COMMIT


def test_build_snapshot_v3_envelope_normalizes_generated_at_and_orders_sports() -> None:
    collect_calls: list[tuple[str, int | None, int]] = []

    def _fake_collect(*, sport, contest_id, standings_limit):
        collect_calls.append((sport, contest_id, standings_limit))
        return live_bundle(sport=sport.lower(), contest_id=str(contest_id))

    envelope = build_snapshot_v3_envelope(
        {"NBA": 188080404, "GOLF": 187937165},
        standings_limit=42,
        generated_at="2026-03-01T12:34:56.999+00:00",
        collector=_fake_collect,
    )

    stamp = "2026-03-01T12:34:56Z"
    sports = envelope["sports"]
    assert envelope["schema_version"] == 3
    assert envelope["snapshot_at"] == stamp
    assert envelope["generated_at"] == sports["golf"]["updated_at"] == sports["nba"]["updated_at"] == stamp
    assert list(sports.keys()) == ["golf", "nba"]
    assert collect_calls == [("GOLF", 187937165, 42), ("NBA", 188080404, 42)]


def test_build_snapshot_v3_envelope_raises_on_validation_errors() -> None:
    # An NFL bundle under the NBA key passes the contract models and fails the hand-written validator.
    bundle = live_bundle(sport="nfl")

    with pytest.raises(ValueError, match="Snapshot v3 validation failed: ") as excinfo:
        build_snapshot_v3_envelope({"NBA": 900}, collector=lambda **_: bundle)

    assert str(excinfo.value) == (
        "Snapshot v3 validation failed: sports.nba.contests[0].sport must match sport key,"
        "sports.nba.contests[0].contest_key must match sport and contest_id"
    )


_PLAYER_C = {"name": "Player C", "player_key": "nba:player-c", "game_status": "In Progress"}


def _bundle_with_vip_lineup(**overrides: Any) -> SourceBundle:
    """A collected bundle with one VIP holding a live and a finished player."""
    slots = [
        {"slot": "PG", "player_name": "Player A", "player_key": "nba:player-a", "salary": 8000, "is_live": True},
        {"slot": "SG", "player_name": "Player B", "player_key": "nba:player-b", "salary": 7000, "is_live": False},
    ]
    vip = {"display_name": "vipuser", "entry_key": "e1", "vip_entry_key": "e1", "rank": 55, "points": 260.75}
    bundle = live_bundle(
        contest_id="188080404",
        name="NBA Single Entry $10 Double Up",
        start_time="2026-02-15T01:00:00Z",
        prize_pool_cents=200000,
        max_entries=229,
        selection_reason={"mode": "explicit_id", "criteria": {"contest_id": "188080404"}},
        players=[_PLAYER_C],
        top_remaining_players=[
            {"player_key": "nba:player-a", "player_name": "Player A", "ownership_remaining_pct": 12.5},
            {"player_key": "nba:player-c", "player_name": "Player C", "ownership_remaining_pct": 9.0},
        ],
        cash_rank=60,
        cash_points=250.5,
        vip_lineups=[{**vip, "pmr": 120.0, "players_live": slots}],
    )
    return replace(bundle, **overrides)


def test_build_snapshot_v3_envelope_surfaces_vip_lineups_and_vip_derived_metrics() -> None:
    envelope = build_snapshot_v3_envelope(
        {"NBA": 188080404},
        generated_at="2026-03-01T12:34:56Z",
        collector=lambda *, sport, contest_id, standings_limit: _bundle_with_vip_lineup(),
    )

    contest = envelope["sports"]["nba"]["contests"][0]
    vip = contest["vip_lineups"][0]
    assert (vip["display_name"], vip["entry_key"], vip["rank"], vip["points"]) == ("vipuser", "e1", 55, 260.75)
    assert [(s["slot"], s["player_key"], s["salary"], s["is_live"]) for s in vip["players_live"]] == [
        ("PG", "nba:player-a", 8000, True),
        ("SG", "nba:player-b", 7000, False),
    ]
    assert contest["metrics"]["distance_to_cash"]["per_vip"] == [
        {
            "vip_entry_key": "e1",
            "entry_key": "e1",
            "display_name": "vipuser",
            "points_delta": 10.25,
            "rank_delta": 5,
        }
    ]
    vip_counts = {row["player_key"]: row["vip_count"] for row in contest["metrics"]["threat"]["top_swing_players"]}
    assert vip_counts == {"nba:player-a": 1, "nba:player-c": 0}


def test_build_snapshot_v3_envelope_stamps_producer_commit() -> None:
    sha = PRODUCER_COMMIT

    envelope = build_snapshot_v3_envelope(
        {"NBA": 188080404},
        generated_at="2026-03-01T12:34:56Z",
        producer_commit=sha,
        collector=lambda *, sport, contest_id, standings_limit: _bundle_with_vip_lineup(),
    )

    assert envelope["producer_commit"] == sha


def test_build_snapshot_v3_envelope_producer_commit_defaults_to_null() -> None:
    envelope = build_snapshot_v3_envelope(
        {"NBA": 188080404},
        generated_at="2026-03-01T12:34:56Z",
        collector=lambda *, sport, contest_id, standings_limit: _bundle_with_vip_lineup(),
    )

    assert "producer_commit" in envelope
    assert envelope["producer_commit"] is None


def test_build_snapshot_v3_envelope_rejects_malformed_producer_commit() -> None:
    with pytest.raises(ValueError, match="producer_commit"):
        build_snapshot_v3_envelope(
            {"NBA": 188080404},
            generated_at="2026-03-01T12:34:56Z",
            producer_commit="not-a-sha",
            collector=lambda *, sport, contest_id, standings_limit: _bundle_with_vip_lineup(),
        )


def _build_with(bundle: SourceBundle) -> dict:
    return build_snapshot_v3_envelope(
        {"NBA": 188080404},
        generated_at="2026-03-01T12:34:56Z",
        collector=lambda *, sport, contest_id, standings_limit: bundle,
    )


def test_a_broken_presence_rule_publishes_with_the_warning_recorded() -> None:
    # Player C is in progress and carries neither stats text nor a projection.
    envelope = _build_with(_bundle_with_vip_lineup())

    assert envelope["presence_warnings"] == [
        {"path": "sports.nba.players[0].stats_text", "rule": "in_progress_player_has_stats"},
        {"path": "sports.nba.players[0].rt_projection", "rule": "in_progress_player_has_stats"},
    ]


def test_presence_warnings_are_an_empty_list_when_no_rule_is_broken() -> None:
    bundle = _bundle_with_vip_lineup(players=[{**_PLAYER_C, "stats_text": "12 pts", "rt_projection": 30.5}])

    assert _build_with(bundle)["presence_warnings"] == []


def test_a_shape_violation_still_raises_even_when_a_presence_rule_is_also_broken() -> None:
    # An unknown contest state is None on the bundle; the contract requires a string.
    bundle = _bundle_with_vip_lineup(state=None)

    with pytest.raises(ValueError, match="Snapshot v3 validation failed"):
        _build_with(bundle)


def test_after_section_runs_once_for_a_sport_after_its_collection() -> None:
    events: list[str] = []

    def _collect(*, sport: str, contest_id: int | None, standings_limit: int):
        events.append(f"collect:{sport}")
        return _bundle_with_vip_lineup()

    build_snapshot_v3_envelope(
        {"NBA": 1},
        generated_at="2026-10-04T12:00:00Z",
        collector=_collect,
        after_section=lambda sport: events.append(f"after:{sport}"),
    )

    assert events == ["collect:NBA", "after:NBA"]
