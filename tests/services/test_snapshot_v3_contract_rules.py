"""Contract rules on the envelope, sports, contests, VIP lineups and trains."""

from __future__ import annotations

import math
from typing import Any

import pytest

from dk_results.services.snapshot_v3.models.envelope import contract_violations
from tests.services.snapshot_v3_validate_builders import CONTEST, GONE, SPORT, edited, faulty_paths

PATH = "sports.nba.contests[0]"
VIP = f"{CONTEST}.vip_lineups.0"
SLOTS = f"{VIP}.players_live"
TRAIN = f"{CONTEST}.train_clusters.0"

NOT_BLANK_CONTEST_FIELDS = ("contest_id", "name", "contest_type", "state", "currency")
REQUIRED_CONTEST_FIELDS = (
    *NOT_BLANK_CONTEST_FIELDS,
    "contest_key",
    "sport",
    "start_time",
    "entry_fee_cents",
    "prize_pool_cents",
    "max_entries",
)

# (edits, the path the violation names)
REJECTED: list[tuple[dict[str, Any], str]] = [
    ({"schema_version": 2}, "schema_version"),
    ({"snapshot_at": GONE}, "snapshot_at"),
    ({"snapshot_at": "nope"}, "snapshot_at"),
    ({"generated_at": GONE}, "generated_at"),
    ({"generated_at": "nope"}, "generated_at"),
    ({"sports": {}}, "sports"),
    ({"sports": {}, "upcoming_contests": {}}, "sports"),
    ({"sports": "nba"}, "sports"),
    ({SPORT: "nba"}, "sports.nba"),
    # sport payload
    ({f"{SPORT}.status": None}, "sports.nba.status"),
    ({f"{SPORT}.status": "weird"}, "sports.nba.status"),
    ({f"{SPORT}.draftkings_sport": "  "}, "sports.nba.draftkings_sport"),
    ({f"{SPORT}.updated_at": "nope"}, "sports.nba.updated_at"),
    ({f"{SPORT}.players": "x"}, "sports.nba.players"),
    ({f"{SPORT}.players.0": "x"}, "sports.nba.players[0]"),
    ({f"{SPORT}.players.0.name": 12}, "sports.nba.players[0].name"),
    ({f"{SPORT}.players.0.name": ""}, "sports.nba.players[0].name"),
    ({f"{SPORT}.players.0.player_key": "  "}, "sports.nba.players[0].player_key"),
    ({f"{SPORT}.players.0.player_key": 5}, "sports.nba.players[0].player_key"),
    ({f"{SPORT}.contests": []}, "sports.nba.contests"),
    ({f"{SPORT}.contests": "x"}, "sports.nba.contests"),
    ({f"{SPORT}.contests.0": "x"}, "sports.nba.contests[0]"),
    ({f"{SPORT}.primary_contest": "x"}, "sports.nba.primary_contest"),
    ({f"{SPORT}.primary_contest.contest_id": "2"}, "sports.nba.primary_contest.contest_id"),
    ({f"{SPORT}.primary_contest.contest_key": "nba:other"}, "sports.nba.primary_contest.contest_key"),
    ({f"{SPORT}.primary_contest.selection_reason": GONE}, "sports.nba.primary_contest.selection_reason"),
    ({f"{SPORT}.primary_contest.selected_at": "nope"}, "sports.nba.primary_contest.selected_at"),
    # contest
    *(({f"{CONTEST}.{field}": GONE}, f"{PATH}.{field}") for field in REQUIRED_CONTEST_FIELDS),
    *(({f"{CONTEST}.{field}": "  "}, f"{PATH}.{field}") for field in NOT_BLANK_CONTEST_FIELDS),
    ({f"{CONTEST}.sport": "nfl"}, f"{PATH}.sport"),
    (
        {f"{CONTEST}.contest_key": "nba:9", f"{SPORT}.primary_contest.contest_key": "nba:9"},
        f"{PATH}.contest_key",
    ),
    ({f"{CONTEST}.start_time": "nope"}, f"{PATH}.start_time"),
    ({f"{CONTEST}.max_entries_per_user": "x"}, f"{PATH}.max_entries_per_user"),
    *(({f"{CONTEST}.completed_at": bad}, f"{PATH}.completed_at") for bad in ("not-a-timestamp", "", 12, None)),
    ({f"{CONTEST}.standings": "x"}, f"{PATH}.standings"),
    ({f"{CONTEST}.standings": None}, f"{PATH}.standings"),
    ({f"{CONTEST}.standings.0": "x"}, f"{PATH}.standings[0]"),
    ({f"{CONTEST}.standings.0.contest_id": "2"}, f"{PATH}.standings[0].contest_id"),
    ({f"{TRAIN}.contest_id": 2}, f"{PATH}.train_clusters[0].contest_id"),
    ({f"{CONTEST}.ownership_watchlist": "bad"}, f"{PATH}.ownership_watchlist"),
    ({f"{CONTEST}.live_metrics": "bad"}, f"{PATH}.live_metrics"),
    ({f"{CONTEST}.live_metrics": {"updated_at": "nope"}}, f"{PATH}.live_metrics.updated_at"),
    ({f"{CONTEST}.live_metrics": {"cash_line": "bad"}}, f"{PATH}.live_metrics.cash_line"),
    # VIP lineups
    ({f"{CONTEST}.vip_lineups": "x"}, f"{PATH}.vip_lineups"),
    ({VIP: "x"}, f"{PATH}.vip_lineups[0]"),
    ({f"{VIP}.contest_id": "188080404"}, f"{PATH}.vip_lineups[0].contest_id"),
    *(
        ({f"{VIP}.{field}": bad}, f"{PATH}.vip_lineups[0].{field}")
        for field, bad in (
            ("rank", "879"),
            ("rank", 879.5),
            ("rank", True),
            ("points", "28.64"),
            ("points", math.nan),
            ("points", math.inf),
            ("pmr", "390"),
            ("pmr", math.nan),
            ("pmr", None),
        )
    ),
    ({SLOTS: "x"}, f"{PATH}.vip_lineups[0].players_live"),
    ({SLOTS: ["x"]}, f"{PATH}.vip_lineups[0].players_live[0]"),
]

LOCKED = {"slot": "UTIL", "player_name": "LOCKED 🔒", "is_locked": True}

# (VIP slot, the slot field the violation names)
BAD_VIP_SLOTS: list[tuple[dict[str, Any], str]] = [
    ({"slot": "UTIL"}, "player_name"),
    ({"player_name": "A"}, "slot"),
    ({"slot": 3, "player_name": "A"}, "slot"),
    ({"slot": "  ", "player_name": "A"}, "slot"),
    ({"slot": "UTIL", "player_name": "A", "is_locked": "yes"}, "is_locked"),
    ({"slot": "UTIL", "player_name": "LOCKED 🔒"}, "is_locked"),
    ({"slot": "UTIL", "player_name": "LOCKED 🔒", "is_locked": False}, "is_locked"),
    ({**LOCKED, "player_key": "nba:1"}, "player_key"),
    ({**LOCKED, "salary": 5000}, "salary"),
    ({**LOCKED, "is_live": False}, "is_live"),
    ({"slot": "DST", "player_name": "Rams "}, "player_name"),
    ({"slot": "DST", "player_name": " Rams"}, "player_name"),
]

ACCEPTED: list[dict[str, Any]] = [
    {},
    {f"{SPORT}.players.0.name": None, f"{SPORT}.players.0.player_key": None},
    {f"{CONTEST}.completed_at": "2026-02-25T09:30:00Z"},
    {f"{CONTEST}.standings.0.contest_id": 188080404, f"{TRAIN}.contest_id": None},
    {f"{VIP}": {"rank": 879, "points": 28.64, "pmr": 390}},
    {SLOTS: [LOCKED]},
    {f"{TRAIN}.entry_keys": ["e1", "unknown"], f"{TRAIN}.sample_entries": [{"entry_key": "unknown"}]},
    {f"{TRAIN}.entry_keys": "ab", f"{TRAIN}.sample_entries": [{"entry_key": "a"}]},
    {f"{TRAIN}.sample_entries": "not-a-list"},
    {f"{TRAIN}.sample_entries": ["not-a-dict", {"entry_key": ""}, {"entry_key": None}]},
]


SWING = f"{CONTEST}.metrics.threat.top_swing_players"

# one edit per rule, with the whole violation it reports
MESSAGES: list[tuple[dict[str, Any], str]] = [
    ({"snapshot_at": "nope"}, "snapshot_at: must be a valid ISO timestamp"),
    ({"sports": {}}, "sports: must contain at least one sport payload when there is no upcoming contest"),
    ({f"{SPORT}.draftkings_sport": " "}, "sports.nba.draftkings_sport: must not be blank"),
    ({f"{SPORT}.players.0.name": " "}, "sports.nba.players[0].name: must be non-blank text"),
    ({f"{SPORT}.contests": []}, "sports.nba.contests: must contain exactly 1 contest"),
    (
        {f"{SPORT}.primary_contest.contest_id": "2"},
        "sports.nba.primary_contest.contest_id: must match contests[0].contest_id",
    ),
    ({f"{CONTEST}.sport": "nfl"}, f"{PATH}.sport: must match sport key"),
    (
        {f"{CONTEST}.contest_key": "nba:9", f"{SPORT}.primary_contest.contest_key": "nba:9"},
        f"{PATH}.contest_key: must match sport and contest_id",
    ),
    ({f"{CONTEST}.standings.0.contest_id": "2"}, f"{PATH}.standings[0].contest_id: must match contest_id"),
    (
        {SLOTS: [{"slot": "UTIL", "player_name": "LOCKED 🔒"}]},
        f"{PATH}.vip_lineups[0].players_live[0].is_locked: must be true for locked slot",
    ),
    ({SLOTS: [{**LOCKED, "salary": 1}]}, f"{PATH}.vip_lineups[0].players_live[0].salary: is forbidden for locked slot"),
    (
        {f"{TRAIN}.lineup": [{"slot": "G", "is_locked": False}]},
        f"{PATH}.train_clusters[0].lineup[0].player_name: is required",
    ),
    ({f"{TRAIN}.entry_keys": 5}, f"{PATH}.train_clusters[0].entry_keys: must be a list"),
    (
        {f"{TRAIN}.sample_entries": [{"entry_key": "e3"}]},
        f"{PATH}.train_clusters[0].sample_entries[0].entry_key: must match entry_keys",
    ),
    (
        {f"{SWING}.0.player_key": "nba:9"},
        f"{PATH}.metrics.threat.top_swing_players[0].player_key: is not in known contest player set",
    ),
    (
        {SWING: [{"player_key": "nba:1", "player_name": "A", "vip_count": 1}] * 2},
        f"{PATH}.metrics.threat.top_swing_players: has duplicate player_key nba:1",
    ),
]


@pytest.mark.parametrize(("edits", "message"), MESSAGES)
def test_the_contract_says_what_is_wrong(edits: dict[str, Any], message: str) -> None:
    assert contract_violations(edited(edits)) == [message]


@pytest.mark.parametrize(("edits", "path"), REJECTED)
def test_the_contract_names_the_faulty_field(edits: dict[str, Any], path: str) -> None:
    assert path in faulty_paths(edits)


@pytest.mark.parametrize(("slot", "field"), BAD_VIP_SLOTS)
def test_the_contract_checks_each_vip_slot(slot: dict[str, Any], field: str) -> None:
    assert f"{PATH}.vip_lineups[0].players_live[0].{field}" in faulty_paths({SLOTS: [slot]})


@pytest.mark.parametrize("sample", ["e3", 3])
def test_a_train_sample_entry_is_one_of_its_entries(sample: object) -> None:
    edits = {f"{TRAIN}.entry_keys": ["e1", "e2"], f"{TRAIN}.sample_entries": [{"entry_key": sample}]}

    assert f"{PATH}.train_clusters[0].sample_entries[0].entry_key" in faulty_paths(edits)


@pytest.mark.parametrize("entry_keys", [5, 1.5, True])
def test_entry_keys_that_cannot_be_listed_are_a_violation(entry_keys: object) -> None:
    assert f"{PATH}.train_clusters[0].entry_keys" in faulty_paths({f"{TRAIN}.entry_keys": entry_keys})


@pytest.mark.parametrize("edits", ACCEPTED)
def test_the_contract_accepts(edits: dict[str, Any]) -> None:
    assert contract_violations(edited(edits)) == []


@pytest.mark.parametrize(
    "stamp",
    [
        "2026-02-25T10:00:00.250Z",
        "2026-02-25T10:00:00+00:00",
        "2026-02-25T10:00:00-05:00",
        "2026-02-25T10:00:00",
        "2026-02-25",
    ],
)
def test_the_contract_accepts_each_supported_timestamp_form(stamp: str) -> None:
    assert contract_violations(edited({"snapshot_at": stamp, f"{SPORT}.updated_at": stamp})) == []


@pytest.mark.parametrize("stamp", ["", " ", "2026-13-01T00:00:00Z", 1_772_013_600])
def test_the_contract_rejects_malformed_timestamps(stamp: object) -> None:
    assert faulty_paths({"snapshot_at": stamp}) == {"snapshot_at"}
