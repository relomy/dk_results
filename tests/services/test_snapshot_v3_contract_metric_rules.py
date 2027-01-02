"""Contract rules on `contest.metrics`, including the swing players' link to the sport's players."""

from __future__ import annotations

from typing import Any

import pytest

from dk_results.services.snapshot_v3.models.envelope import contract_violations
from tests.services.snapshot_v3_validate_builders import CONTEST, GONE, METRICS, SPORT, edited, faulty_paths

PATH = "sports.nba.contests[0].metrics"
LIVE = f"{CONTEST}.live_metrics"
SWINGS = f"{METRICS}.threat.top_swing_players"
THREAT = f"{METRICS}.threat"
PLAYERS = f"{SPORT}.players"
VIP_SLOTS = f"{CONTEST}.vip_lineups.0.players_live"

NON_CASHING = {
    "users_not_cashing": 40,
    "avg_pmr_remaining": 123.46,
    "top_remaining_players": [{"player_name": "A", "ownership_remaining_pct": 62.5}],
}
FIELD_REMAINING = {
    "leverage_semantics": "positive=unique",
    "field_remaining_scope": "contest_field",
    "field_remaining_source": "contest_standings_mean",
    "field_remaining_pct": 41.24,
    "field_remaining_is_partial": False,
}
LEVERAGE = {
    "vip_entry_key": "v1",
    "entry_key": "e1",
    "display_name": "Alice",
    "vip_remaining_pct": 25.0,
    "field_remaining_pct": 40.0,
    "uniqueness_delta_pct": 15.0,
    "is_partial": False,
}
SUMMARY_ROW = {
    "vip_entry_key": "v1",
    "entry_key": "e1",
    "display_name": "Alice",
    "total_ownership_pct": 10.0,
    "is_partial": False,
}
SUMMARY = {"source": "vip_lineup_players", "scope": "vip_lineup", "per_vip": [SUMMARY_ROW]}


def _top_players(count: int) -> list[dict[str, Any]]:
    return [{"player_name": f"P{index}", "ownership_remaining_pct": 5.0} for index in range(count)]


def _swing(player_key: str) -> dict[str, Any]:
    return {"player_key": player_key, "player_name": "A", "vip_count": 1}


def _with_field_remaining(**changes: Any) -> dict[str, Any]:
    return {key: value for key, value in {**FIELD_REMAINING, **changes}.items() if value is not GONE}


# (edits, the path the violation names)
REJECTED: list[tuple[dict[str, Any], str]] = [
    ({f"{LIVE}": {"updated_at": "x", "avg_salary_per_player_remaining": 1.0}}, "live"),
    ({f"{METRICS}.updated_at": "not-a-timestamp"}, "updated_at"),
    ({f"{METRICS}.distance_to_cash": "bad"}, "distance_to_cash"),
    ({f"{METRICS}.distance_to_cash.per_vip.0.points_delta": GONE}, "distance_to_cash.per_vip[0].points_delta"),
    ({THREAT: "bad"}, "threat"),
    ({f"{METRICS}.non_cashing": "bad"}, "non_cashing"),
    *(
        ({f"{METRICS}.non_cashing": {**NON_CASHING, field: bad}}, f"non_cashing.{field}")
        for field, bad in (
            ("users_not_cashing", "40"),
            ("users_not_cashing", 4.5),
            ("users_not_cashing", True),
            ("users_not_cashing", None),
            ("avg_pmr_remaining", "1.0"),
            ("avg_pmr_remaining", None),
            ("avg_pmr_remaining", float("nan")),
            ("top_remaining_players", "bad"),
            ("top_remaining_players", None),
            ("top_remaining_players", _top_players(11)),
        )
    ),
    ({f"{METRICS}.non_cashing": {"avg_pmr_remaining": 1.0}}, "non_cashing.users_not_cashing"),
    ({f"{METRICS}.non_cashing": {"users_not_cashing": 1}}, "non_cashing.avg_pmr_remaining"),
    *(
        (
            {f"{METRICS}.non_cashing": {**NON_CASHING, "top_remaining_players": [row]}},
            f"non_cashing.top_remaining_players[0]{field}",
        )
        for row, field in (
            ("bad", ""),
            ({"ownership_remaining_pct": 5.0}, ".player_name"),
            ({"player_name": "", "ownership_remaining_pct": 5.0}, ".player_name"),
            ({"player_name": "A"}, ".ownership_remaining_pct"),
            ({"player_name": "A", "ownership_remaining_pct": "5"}, ".ownership_remaining_pct"),
        )
    ),
    ({f"{METRICS}.ownership_summary": "x"}, "ownership_summary"),
    *(
        (
            {f"{METRICS}.ownership_summary": {**SUMMARY, "per_vip": [{**SUMMARY_ROW, field: "  "}]}},
            f"ownership_summary.per_vip[0].{field}",
        )
        for field in ("vip_entry_key", "entry_key", "display_name")
    ),
    ({THREAT: {**FIELD_REMAINING, "vip_vs_field_leverage": ["x"]}}, "threat.vip_vs_field_leverage[0]"),
    *(
        (
            {THREAT: {**FIELD_REMAINING, "vip_vs_field_leverage": [{**LEVERAGE, field: "  "}]}},
            f"threat.vip_vs_field_leverage[0].{field}",
        )
        for field in ("vip_entry_key", "entry_key", "display_name")
    ),
    ({THREAT: {"vip_vs_field_leverage": [LEVERAGE]}}, "threat"),
    # field-remaining keys appear together
    *(({THREAT: _with_field_remaining(**{key: GONE})}, "threat") for key in FIELD_REMAINING),
    *(({THREAT: {key: value}}, "threat") for key, value in FIELD_REMAINING.items()),
    *(
        ({THREAT: _with_field_remaining(**{key: bad})}, f"threat.{key}")
        for key, bad in (
            ("leverage_semantics", "negative=unique"),
            ("field_remaining_scope", "watchlist"),
            ("field_remaining_source", "other"),
            ("field_remaining_pct", "41"),
            ("field_remaining_is_partial", "no"),
        )
    ),
    # swing players
    ({f"{SWINGS}.0": {}}, "threat.top_swing_players[0].player_key"),
    ({f"{SWINGS}.0": {}}, "threat.top_swing_players[0].player_name"),
    ({f"{SWINGS}.0.player_key": "nba:999"}, "threat.top_swing_players[0].player_key"),
    ({SWINGS: [_swing("nba:1"), _swing("nba:1")]}, "threat.top_swing_players"),
]

ACCEPTED: list[dict[str, Any]] = [
    {f"{LIVE}": {"updated_at": "2026-02-25T10:00:00Z", "avg_salary_per_player_remaining": 6543.22}},
    {f"{METRICS}.non_cashing": {**NON_CASHING, "top_remaining_players": _top_players(10)}},
    {f"{METRICS}.non_cashing": {"users_not_cashing": 3, "avg_pmr_remaining": 0.0}},
    {THREAT: FIELD_REMAINING},
    {THREAT: {**FIELD_REMAINING, "vip_vs_field_leverage": [LEVERAGE]}},
    # no player is known, so the swing players go unchecked
    {PLAYERS: [], f"{SWINGS}.0.player_key": "nba:404"},
    # a VIP slot's player is known
    {PLAYERS: [], VIP_SLOTS: [{"slot": "G", "player_name": "B", "player_key": "nba:2"}], SWINGS: [_swing("nba:2")]},
    # a blank swing key is neither unknown nor a repeat
    {SWINGS: [_swing("  "), _swing("  ")]},
    {f"{METRICS}.distance_to_cash.per_vip.0.vip_entry_key": "  "},
]


@pytest.mark.parametrize(("edits", "path"), REJECTED)
def test_the_contract_names_the_faulty_metric(edits: dict[str, Any], path: str) -> None:
    expected = "sports.nba.contests[0].live_metrics.updated_at" if path == "live" else f"{PATH}.{path}"

    assert expected in faulty_paths(edits)


@pytest.mark.parametrize("bad", ["6000", None, True, float("nan"), float("inf"), -1.0])
def test_the_contract_rejects_a_malformed_average_salary(bad: object) -> None:
    edits = {LIVE: {"updated_at": "2026-02-25T10:00:00Z", "avg_salary_per_player_remaining": bad}}

    assert "sports.nba.contests[0].live_metrics.avg_salary_per_player_remaining" in faulty_paths(edits)


@pytest.mark.parametrize("edits", ACCEPTED)
def test_the_contract_accepts(edits: dict[str, Any]) -> None:
    assert contract_violations(edited(edits)) == []
