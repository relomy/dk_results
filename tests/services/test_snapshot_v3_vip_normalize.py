"""VIP normalization's player-key and VIP-row handling of malformed and ambiguous dict input.

Dict-only tests: the real collector never produces these shapes (non-dict rows, non-list ownership
lists, VIP rows without an entry key, top-remaining rows for players missing from the pool, padded pool
names), so they call vip_normalize directly. relomy/dk_results#348
deletes them together with the defensive dict handling (spec #341 stories 18 and 20).
"""

from typing import Any

from dk_results.services.snapshot_v3.derive import derive_threat
from dk_results.services.snapshot_v3.vip_normalize import (
    _build_unique_name_to_player_key_from_vip_lineups,
    _merge_unique_name_to_player_keys,
    _normalize_ownership_top_lists,
    _normalize_players,
    _normalize_vip_lineup_rows,
)


def _bundle(
    *,
    players: list[Any] | None = None,
    vip_lineups: list[Any] | None = None,
    standings: list[Any] | None = None,
    ownership: dict[str, Any] | None = None,
    sport: str = "NBA",
) -> dict[str, Any]:
    """The players, VIP lineups and ownership lists vip_normalize makes of raw sections, in collector order."""
    players_out, name_to_key = _normalize_players(list(players or []), sport)
    vip_out = _normalize_vip_lineup_rows(list(vip_lineups or []), list(standings or []), sport, name_to_key)
    name_to_key = _merge_unique_name_to_player_keys(
        name_to_key, _build_unique_name_to_player_key_from_vip_lineups(vip_out)
    )
    ownership_out = _normalize_ownership_top_lists(dict(ownership or {}), name_to_key)
    return {"players": players_out, "vip_lineups": vip_out, "ownership": ownership_out}


def test_players_drop_non_dicts_trim_names_and_key_only_named_rows() -> None:
    players = [
        "not-a-row",
        {"name": " Al Ho ", "team": "BOS", "position": "PG", "salary": 5000.4},
        {"name": "Bo", "player_key": 123},
        {"salary": 1},
    ]

    bundle = _bundle(players=players)

    assert bundle["players"] == [
        {"name": "Al Ho", "team": "BOS", "position": "PG", "salary": 5000.4, "player_key": "nba:al-ho:bos:5000:pg"},
        {"name": "Bo", "player_key": "123"},
        {"salary": 1},
    ]


def test_ambiguous_player_name_never_backfills_a_vip_slot_key() -> None:
    players = [{"name": "Dup", "player_key": "k1"}, {"name": "Dup", "player_key": "k2"}]
    vip_lineups = [{"entry_key": "e1", "players": [{"name": "Dup", "pos": "PG", "salary": 5000}]}]

    bundle = _bundle(players=players, vip_lineups=vip_lineups)

    assert bundle["vip_lineups"][0]["players_live"] == [
        {"slot": "PG", "player_name": "Dup", "player_key": "nba:dup:na:5000:pg", "salary": 5000, "is_live": False}
    ]


def test_conflicting_vip_slot_key_drops_the_name_from_top_remaining_backfill() -> None:
    players = [{"name": "Al", "player_key": "k1"}, {"name": "Bo", "player_key": "k2"}]
    vip_lineups = [{"entry_key": "e1", "players": [{"name": "Al", "pos": "PG", "player_key": "k9"}]}]
    top = ["not-a-row", {"player_name": "Al"}, {"player_name": " Bo "}, {"player_name": "Cy", "player_key": 7}]

    bundle = _bundle(
        players=players,
        vip_lineups=vip_lineups,
        ownership={"top_remaining_players": top, "non_cashing_top_remaining_players": "not-a-list"},
    )

    assert bundle["vip_lineups"][0]["players_live"][0]["player_key"] == "k9"
    assert bundle["ownership"]["top_remaining_players"] == [
        {"player_name": "Al"},
        {"player_name": "Bo", "player_key": "k2"},
        {"player_name": "Cy", "player_key": "7"},
    ]
    assert bundle["ownership"]["non_cashing_top_remaining_players"] == "not-a-list"


def test_vip_rows_drop_non_dicts_and_unnamed_slots_and_skip_malformed_standings() -> None:
    vip_lineups = [
        "not-a-row",
        {"display_name": "Vee", "players": ["not-a-slot", {"name": "  "}, {"name": "Cy", "pos": "F"}]},
    ]
    standings = ["not-a-row", {"username": " vee ", "entry_key": "e5"}]

    bundle = _bundle(vip_lineups=vip_lineups, standings=standings)

    assert bundle["vip_lineups"] == [
        {
            "display_name": "Vee",
            "entry_key": "e5",
            "vip_entry_key": "e5",
            "players_live": [{"slot": "F", "player_name": "Cy", "player_key": "nba:cy:na:na:f", "is_live": False}],
        }
    ]


def test_vip_without_an_entry_key_is_kept_with_its_slots() -> None:
    raw = _bundle(
        standings=[{"entry_key": "e1"}, {"entry_key": "e2"}],
        vip_lineups=[
            {"entry_key": "e1", "display_name": "keep"},
            {"user": "vip-without-key", "players": [{"name": "A", "pos": "UTIL"}]},
        ],
    )

    assert raw["vip_lineups"] == [
        {"entry_key": "e1", "vip_entry_key": "e1", "display_name": "keep"},
        {
            "display_name": "vip-without-key",
            "players_live": [{"slot": "UTIL", "player_name": "A", "player_key": "nba:a:na:na:util", "is_live": False}],
        },
    ]


def test_vip_entry_key_is_not_backfilled_from_an_ambiguous_display_name() -> None:
    raw = _bundle(
        standings=[
            {"entry_key": "e1", "username": "dup-user"},
            {"entry_key": "e2", "username": "dup-user"},
        ],
        vip_lineups=[
            {"user": "dup-user", "players": [{"name": "A", "pos": "UTIL"}]},
        ],
    )

    assert raw["vip_lineups"] == [
        {
            "display_name": "dup-user",
            "players_live": [{"slot": "UTIL", "player_name": "A", "player_key": "nba:a:na:na:util", "is_live": False}],
        }
    ]


def test_top_remaining_players_take_their_key_from_vip_slots_when_players_missing() -> None:
    raw = _bundle(
        vip_lineups=[
            {
                "user": "vip1",
                "players": [
                    {"name": "Player A", "salary": "$10,300", "timeStatus": "In Progress"},
                ],
            }
        ],
        ownership={"non_cashing_top_remaining_players": [{"player_name": "Player A", "ownership_remaining_pct": 80.0}]},
    )
    vip_slot = raw["vip_lineups"][0]["players_live"][0]
    top_row = raw["ownership"]["non_cashing_top_remaining_players"][0]
    threat = derive_threat(raw)

    assert vip_slot["player_key"] == "nba:player-a:na:10300:na"
    assert top_row["player_key"] == "nba:player-a:na:10300:na"
    assert threat is None  # an empty player pool has no Game status


def test_player_names_are_trimmed_in_players_and_top_remaining() -> None:
    raw = _bundle(
        sport="NFL",
        players=[{"name": "Rams ", "position": "DST", "salary": 3000, "team": "LAR"}],
        ownership={
            "top_remaining_players": [{"player_name": "Rams ", "ownership_remaining_pct": 40.0}],
            "non_cashing_top_remaining_players": [{"player_name": "Jets ", "ownership_remaining_pct": 30.0}],
        },
    )

    assert [row["name"] for row in raw["players"]] == ["Rams"]
    assert [row["player_name"] for row in raw["ownership"]["top_remaining_players"]] == ["Rams"]
    assert [row["player_name"] for row in raw["ownership"]["non_cashing_top_remaining_players"]] == ["Jets"]
