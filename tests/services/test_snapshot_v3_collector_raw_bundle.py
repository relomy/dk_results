"""The collected bundle's shape and its VIP name-to-player-key mapping."""

import json

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.collector import collect_raw_bundle, collect_snapshot
from dk_results.services.snapshot_v3.derive import derive_threat
from dk_results.services.snapshot_v3.vip_normalize import _build_unique_name_to_player_key_from_vip_lineups
from tests.services.collector_edges import STANDINGS_HEADER

_POOL = [
    ["PG", "Alpha", "101", "PG", "9000", "In Progress", "BOS"],
    ["SG", "Bravo", "102", "SG", "8000", "Final", "BOS"],
]
_ALPHA_CARD = {"displayName": "Alpha", "rosterPosition": "PG", "score": "30", "draftableId": 101}


def _collect(make_sources, make_dk, make_contest_db, *, entries, scorecards, vips, standings_limit=10) -> dict:
    """NBA contest 123 (1 paid position) over a two-player pool; ``entries`` are standings rows without the header."""
    row = ContestRow(
        dk_id=123, name="Contest", draft_group=8, positions_paid=1, start_date="2026-10-04", entry_fee=5, entries=2
    )
    dk = make_dk(standings_rows=[STANDINGS_HEADER, *entries], salary_rows=_POOL, scorecards=scorecards)
    sources = make_sources(dk, make_contest_db(by_id=row), vips=vips)
    return collect_snapshot(sport="NBA", contest_id=123, standings_limit=standings_limit, sources=sources).bundle


def test_build_unique_name_to_player_key_maps_single_source() -> None:
    vip_lineups = [{"players_live": [{"player_name": "Player A", "player_key": "nba:1"}]}]
    assert _build_unique_name_to_player_key_from_vip_lineups(vip_lineups) == {"player a": "nba:1"}


def test_build_unique_name_to_player_key_drops_ambiguous_name() -> None:
    vip_lineups = [
        {"players_live": [{"player_name": "Player A", "player_key": "nba:1"}]},
        {"players_live": [{"player_name": "Player A", "player_key": "nba:2"}]},
    ]
    assert _build_unique_name_to_player_key_from_vip_lineups(vip_lineups) == {}


def test_build_unique_name_to_player_key_skips_non_list_players_live() -> None:
    vip_lineups = json.loads('[{"players_live": "not-a-list"}, "not-a-dict"]')
    assert _build_unique_name_to_player_key_from_vip_lineups(vip_lineups) == {}


_TRAIN = {
    "cluster_id": "11336cf72c7e",
    "cluster_rule": "salary_remaining<=40000_and_same_points_pmr",
    "user_count": 2,
    "rank": 1,
    "points": 50.0,
    "pmr": 10.0,
    "lineup_signature": "Alpha|Bravo",
    "entry_keys": ["e1", "e2"],
}


def _standings_row(rank, entry_key, username, remaining_salary, *, is_vip=False) -> dict:
    return {
        "rank": rank,
        "entry_key": entry_key,
        "username": username,
        "pmr": 10.0,
        "points": 50.0,
        "payout_cents": None,
        "is_cashing": True,
        "ownership_remaining_total_pct": 0.0,
        "remaining_salary": remaining_salary,
        "is_vip": is_vip,
    }


def test_collect_snapshot_returns_expected_raw_shape(make_sources, make_dk, make_contest_db) -> None:
    lineup = "PG Alpha SG Bravo"
    raw = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=[["1", "e1", "vip1", "10", "50", lineup], ["2", "e2", "rival", "10", "50", lineup]],
        scorecards={"e1": [_ALPHA_CARD]},
        vips=["vip1"],
    )

    assert raw["sport"] == "NBA"
    assert raw["contest"]["contest_id"] == 123
    assert raw["selected_contest_id"] == 123
    # The parser sets a VIP's lineup a second time, so its remaining salary drops by the lineup twice.
    assert raw["standings"] == [
        _standings_row(1, "e1", "vip1", 16000, is_vip=True),
        _standings_row(2, "e2", "rival", 33000),
    ]
    assert raw["vip_lineups"] == [
        {
            "display_name": "vip1",
            "entry_key": "e1",
            "vip_entry_key": "e1",
            "rank": 1,
            "points": 50.0,
            "pmr": 10.0,
            "players_live": [
                {
                    "slot": "PG",
                    "player_name": "Alpha",
                    "player_key": "nba:alpha:bos:9000:pg",
                    "salary": 9000,
                    "is_live": False,
                }
            ],
        }
    ]
    assert raw["train_clusters"] == [_TRAIN]


def test_collect_snapshot_does_not_truncate_trains(make_sources, make_dk, make_contest_db) -> None:
    lineup = "PG Alpha SG Bravo"
    raw = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=[["1", "e1", "u1", "10", "50", lineup], ["2", "e2", "u2", "10", "50", lineup]],
        scorecards={},
        vips=[],
        standings_limit=1,
    )

    assert [row["entry_key"] for row in raw["standings"]] == ["e1"]
    assert raw["train_clusters"] == [_TRAIN]  # e2 stays in its cluster though the standings cut dropped it


def test_collect_snapshot_marks_textual_live_status_as_live(make_sources, make_dk, make_contest_db) -> None:
    scorecards = {
        "e1": [
            {"displayName": "Player A", "rosterPosition": "PG", "score": "5", "timeRemaining": "In Progress"},
            {"displayName": "Player B", "rosterPosition": "SG", "score": "5", "timeRemaining": "Final"},
        ]
    }
    raw = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=[["1", "e1", "vip1", "10", "50", ""]],
        scorecards=scorecards,
        vips=["vip1"],
    )
    players_live = raw["vip_lineups"][0]["players_live"]

    assert players_live[0]["player_name"] == "Player A"
    assert players_live[0]["is_live"] is True
    assert players_live[1]["player_name"] == "Player B"
    assert players_live[1]["is_live"] is False


def test_collect_raw_bundle_maps_top_remaining_players_from_vip_slots_when_players_missing(monkeypatch) -> None:
    monkeypatch.setattr(
        "dk_results.services.snapshot_v3.collector._collect_source_snapshot",
        lambda **_kwargs: {
            "sport": "NBA",
            "contest": {"contest_id": "123", "name": "Contest"},
            "selection": {"selected_contest_id": "123", "reason": {"mode": "explicit_id"}},
            "standings": [],
            "vip_lineups": [
                {
                    "user": "vip1",
                    "players": [
                        {"name": "Player A", "salary": "$10,300", "timeStatus": "In Progress"},
                    ],
                }
            ],
            "train_clusters": [],
            "players": [],
            "cash_line": {},
            "ownership": {
                "non_cashing_top_remaining_players": [{"player_name": "Player A", "ownership_remaining_pct": 80.0}]
            },
            "metadata": {},
            "truncation": {},
            "candidates": [],
        },
    )

    raw = collect_raw_bundle(sport="NBA", contest_id=123, standings_limit=10)
    vip_slot = raw["vip_lineups"][0]["players_live"][0]
    top_row = raw["ownership"]["non_cashing_top_remaining_players"][0]
    threat = derive_threat(raw)

    assert vip_slot["player_key"] == "nba:player-a:na:10300:na"
    assert top_row["player_key"] == "nba:player-a:na:10300:na"
    assert threat is None  # an empty player pool has no Game status


def test_collect_raw_bundle_trims_player_names_in_players_and_top_remaining(monkeypatch) -> None:
    monkeypatch.setattr(
        "dk_results.services.snapshot_v3.collector._collect_source_snapshot",
        lambda **_kwargs: {
            "sport": "NFL",
            "contest": {"contest_id": "123", "name": "Contest"},
            "selection": {"selected_contest_id": "123", "reason": {"mode": "explicit_id"}},
            "standings": [],
            "vip_lineups": [],
            "train_clusters": [],
            "players": [{"name": "Rams ", "position": "DST", "salary": 3000, "team": "LAR"}],
            "cash_line": {},
            "ownership": {
                "top_remaining_players": [{"player_name": "Rams ", "ownership_remaining_pct": 40.0}],
                "non_cashing_top_remaining_players": [{"player_name": "Jets ", "ownership_remaining_pct": 30.0}],
            },
            "metadata": {},
            "truncation": {},
            "candidates": [],
        },
    )

    raw = collect_raw_bundle(sport="NFL", contest_id=123, standings_limit=10)

    assert [row["name"] for row in raw["players"]] == ["Rams"]
    assert [row["player_name"] for row in raw["ownership"]["top_remaining_players"]] == ["Rams"]
    assert [row["player_name"] for row in raw["ownership"]["non_cashing_top_remaining_players"]] == ["Jets"]
