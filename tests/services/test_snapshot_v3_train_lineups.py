"""`train_clusters[].lineup`: a train's slots and salaries, collected from made-up salary and standings files."""

from collections.abc import Callable
from typing import Any

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.validate_shape import _validate_train_cluster_references
from tests.services.conftest import STANDINGS_HEADER

_NBA_SLOTS = ("PG", "SG", "SF", "PF", "C", "G", "F", "UTIL")


def _salary(name: str, draftable_id: str, salary: int, *, pos: str, roster: str = "") -> list[str]:
    return [pos, name, draftable_id, roster or pos, str(salary), "In Progress", "BOS"]


def _lineup(slots: tuple[str, ...], names: list[str]) -> str:
    return " ".join(f"{slot} {name}" for slot, name in zip(slots, names, strict=False))


@pytest.fixture
def collect(make_sources, make_dk, make_contest_db) -> Callable[..., SourceBundle]:
    """``collect(sport, pool, lineups)``: contest 123 where entry ``e<n>`` holds ``lineups[n - 1]``, all tied."""

    def run(sport: str, pool: list[list[str]], lineups: list[str], *, scorecards=None) -> SourceBundle:
        entries = [[str(n), f"e{n}", f"user{n}", "10", "50", lineup] for n, lineup in enumerate(lineups, start=1)]
        row = ContestRow(
            dk_id=123, name="Contest", draft_group=8, positions_paid=1, start_date="2026-10-04", entry_fee=5, entries=9
        )
        dk = make_dk(standings_rows=[STANDINGS_HEADER, *entries], salary_rows=pool, scorecards={"e1": scorecards or []})
        vips = ["user1"] if scorecards else []
        sources = make_sources(dk, make_contest_db(by_id=row), vips=vips)
        return collect_snapshot(sport=sport, contest_id=123, sources=sources)

    return run


def _nba_pool(first: str = "P1") -> tuple[list[list[str]], list[str]]:
    names = [first, "P2", "P3", "P4", "P5", "P6", "P7", "P8"]
    pool = [_salary(name, str(100 + n), 5000 + n * 100, pos="PG") for n, name in enumerate(names)]
    return pool, names


def test_classic_lineup_lists_every_slot_in_roster_order_with_keys_and_salaries(collect) -> None:
    pool, names = _nba_pool()
    text = _lineup(_NBA_SLOTS, names)

    (train,) = collect("NBA", pool, [text, text]).train_clusters

    assert train["lineup"] == [
        {
            "slot": slot,
            "player_name": name,
            "player_key": f"nba:{name.lower()}:bos:{5000 + n * 100}:pg",
            "salary": 5000 + n * 100,
            "is_locked": False,
        }
        for n, (slot, name) in enumerate(zip(_NBA_SLOTS, names, strict=True))
    ]
    assert train["lineup_signature"] == "|".join(names)


def test_showdown_captain_joins_the_pool_row_on_its_key_at_the_captain_salary(collect) -> None:
    names = ["Cap", "U1", "U2", "U3", "U4", "U5"]
    pool = [
        row
        for n, name in enumerate(names)
        for row in (
            _salary(name, str(100 + n), 9000, pos="F", roster="CPT"),
            _salary(name, str(200 + n), 6000, pos="F", roster="UTIL"),
        )
    ]
    text = _lineup(("CPT", *["UTIL"] * 5), names)

    bundle = collect("NBAShowdown", pool, [text, text])

    captain, *others = bundle.train_clusters[0]["lineup"]
    (pool_row,) = [row for row in bundle.players if row["name"] == "Cap"]
    assert (captain["slot"], captain["player_name"], captain["salary"]) == ("CPT", "Cap", 9000)
    assert captain["player_key"] == pool_row["player_key"]
    assert pool_row["salary"] == 6000
    assert [(slot["slot"], slot["salary"]) for slot in others] == [("UTIL", 6000)] * 5


def test_golf_lineup_keeps_hidden_slots_without_a_name_key_or_salary(collect) -> None:
    names = [f"Golfer {letter}" for letter in "ABCDEF"]
    pool = [_salary(name, str(100 + n), 8000, pos="G") for n, name in enumerate(names)]
    text = _lineup(("G",) * 6, [*names[:4], "LOCKED 🔒", "LOCKED 🔒"])

    (train,) = collect("GOLF", pool, [text, text]).train_clusters

    assert [slot.get("player_name") for slot in train["lineup"]] == [*names[:4], None, None]
    assert train["lineup"][4:] == [{"slot": "G", "is_locked": True}] * 2


def test_lineup_is_left_out_when_the_roster_is_not_full(collect) -> None:
    pool, names = _nba_pool()
    short = _lineup(_NBA_SLOTS[:7], names[:7])

    (train,) = collect("NBA", pool, [short, short]).train_clusters

    assert "lineup" not in train
    assert train["lineup_signature"] == "|".join(names[:7])


def test_a_name_ambiguous_in_the_pool_takes_no_key_from_the_vip_slots(collect) -> None:
    # "Dup" and "dup" share one lookup name in the pool; the VIP's Scorecard alone would give it a single key.
    pool, names = _nba_pool("Dup")
    pool.append(_salary("dup", "999", 4000, pos="PG"))
    text = _lineup(_NBA_SLOTS, names)
    card = {"displayName": "Dup", "rosterPosition": "PG", "timeRemaining": "10"}

    bundle = collect("NBA", pool, [text, text], scorecards=[card])

    assert "player_key" in bundle.vip_lineups[0]["players_live"][0]
    first = bundle.train_clusters[0]["lineup"][0]
    assert (first["player_name"], "player_key" in first) == ("Dup", False)


@pytest.mark.parametrize(
    ("slot", "expected"),
    [
        ("x", "must be an object"),
        ({"is_locked": True}, ".slot is required"),
        ({"slot": "G"}, ".is_locked must be a boolean"),
        ({"slot": "G", "is_locked": False}, ".player_name is required"),
        ({"slot": "G", "is_locked": True, "player_name": "A"}, ".player_name is forbidden for locked slot"),
        ({"slot": "G", "is_locked": True, "player_key": "k"}, ".player_key is forbidden for locked slot"),
        ({"slot": "G", "is_locked": True, "salary": 1}, ".salary is forbidden for locked slot"),
    ],
)
def test_validator_rejects_a_bad_train_slot(slot: Any, expected: str) -> None:
    (violation,) = _validate_train_cluster_references("golf", {"train_clusters": [{"lineup": [slot]}]})

    assert violation.startswith("sports.golf.contests[0].train_clusters[0].lineup[0]")
    assert violation.endswith(expected)


def test_validator_rejects_a_lineup_that_is_not_a_list() -> None:
    assert _validate_train_cluster_references("golf", {"train_clusters": [{"lineup": None}]}) == [
        "sports.golf.contests[0].train_clusters[0].lineup has invalid type"
    ]


def test_validator_rejects_an_empty_lineup() -> None:
    assert _validate_train_cluster_references("golf", {"train_clusters": [{"lineup": []}]}) == [
        "sports.golf.contests[0].train_clusters[0].lineup must not be empty"
    ]
