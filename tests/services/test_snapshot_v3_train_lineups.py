"""`train_clusters[].lineup`: a train's slots and salaries, collected from made-up salary and standings files."""

from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dk_results.domain.contest_standings import ContestStandings, parse_contest_standings
from dk_results.domain.sport import SPORT_REGISTRY, SOCShowdownSport, Sport
from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3 import sections
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.validate import validate_v3_envelope
from tests.services.conftest import SALARY_HEADER, STANDINGS_HEADER
from tests.services.snapshot_v3_validate_builders import _valid_envelope

_NBA_SLOTS = ("PG", "SG", "SF", "PF", "C", "G", "F", "UTIL")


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


@pytest.fixture
def row(salary_row) -> Callable[..., list[str]]:
    def build(name: str, draftable_id: str, salary: int, *, pos: str, roster: str | None = None) -> list[str]:
        return salary_row(name, "BOS", "In Progress", draftable_id, pos=pos, salary=salary, roster=roster)

    return build


@pytest.fixture
def nba_pool(row) -> Callable[..., tuple[list[list[str]], list[str]]]:
    def build(first: str = "P1") -> tuple[list[list[str]], list[str]]:
        names = [first, "P2", "P3", "P4", "P5", "P6", "P7", "P8"]
        return [row(name, str(100 + n), 5000 + n * 100, pos="PG") for n, name in enumerate(names)], names

    return build


def test_classic_lineup_lists_every_slot_in_roster_order_with_keys_and_salaries(collect, nba_pool) -> None:
    pool, names = nba_pool()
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


def test_showdown_captain_joins_the_pool_row_on_its_key_at_the_captain_salary(collect, row) -> None:
    names = ["Cap", "U1", "U2", "U3", "U4", "U5"]
    pool = [
        listing
        for n, name in enumerate(names)
        for listing in (
            row(name, str(100 + n), 9000, pos="F", roster="CPT"),
            row(name, str(200 + n), 6000, pos="F", roster="UTIL"),
        )
    ]
    text = _lineup(("CPT", *["UTIL"] * 5), names)

    bundle = collect("NBAShowdown", pool, [text, text])

    captain, *others = bundle.train_clusters[0]["lineup"]
    (pool_row,) = [player for player in bundle.players if player["name"] == "Cap"]
    assert (captain["slot"], captain["player_name"], captain["salary"]) == ("CPT", "Cap", 9000)
    assert captain["player_key"] == pool_row["player_key"]
    assert pool_row["salary"] == 6000
    assert [(slot["slot"], slot["salary"]) for slot in others] == [("UTIL", 6000)] * 5


def test_golf_lineup_keeps_hidden_slots_without_a_name_key_or_salary(collect, row) -> None:
    names = [f"Golfer {letter}" for letter in "ABCDEF"]
    pool = [row(name, str(100 + n), 8000, pos="G") for n, name in enumerate(names)]
    text = _lineup(("G",) * 6, [*names[:4], "LOCKED 🔒", "LOCKED 🔒"])

    (train,) = collect("GOLF", pool, [text, text]).train_clusters

    assert [slot.get("player_name") for slot in train["lineup"]] == [*names[:4], None, None]
    assert train["lineup"][4:] == [{"slot": "G", "is_locked": True}] * 2


def test_lineup_is_left_out_when_the_roster_is_not_full(collect, nba_pool) -> None:
    pool, names = nba_pool()
    short = _lineup(_NBA_SLOTS[:7], names[:7])

    (train,) = collect("NBA", pool, [short, short]).train_clusters

    assert "lineup" not in train
    assert train["lineup_signature"] == "|".join(names[:7])


def test_a_name_ambiguous_in_the_pool_takes_no_key_from_the_vip_slots(collect, row, nba_pool) -> None:
    # "Dup" and "dup" share one lookup name in the pool; the VIP's Scorecard alone would give it a single key.
    pool, names = nba_pool("Dup")
    pool.append(row("dup", "999", 4000, pos="PG"))
    text = _lineup(_NBA_SLOTS, names)
    card = {"displayName": "Dup", "rosterPosition": "PG", "timeRemaining": "10"}

    bundle = collect("NBA", pool, [text, text], scorecards=[card])

    assert bundle.vip_lineups[0]["players_live"][0]["player_key"] == "nba:dup:na:5000:pg"
    first = bundle.train_clusters[0]["lineup"][0]
    assert (first["player_name"], "player_key" in first) == ("Dup", False)


# The lineups DraftKings would list for the sports whose ``positions`` is only a stand-in; none is from a real file.
_STAND_IN_ROSTERS = {
    "PGAShowdown": ("G",) * 6,
    "SOCShowdown": ("CPT", *["FLEX"] * 5),
    "TEN": ("P",) * 6,
    "MMA": ("F",) * 6,
    "NAS": ("D",) * 6,
    "NHL": ("C", "C", "W", "W", "W", "D", "D", "G", "UTIL"),
}


@pytest.mark.parametrize("sport", SPORT_REGISTRY.values(), ids=SPORT_REGISTRY.keys())
def test_every_sports_real_slot_list_gets_a_lineup(sport: type[Sport], salary_row) -> None:
    slots = _STAND_IN_ROSTERS.get(sport.name, sport.positions)
    names = [f"Athlete{n}" for n in range(len(slots))]
    pool = [
        salary_row(name, "BOS", "In Progress", str(100 + n), pos="X", salary=5000, roster=slot)
        for n, (name, slot) in enumerate(zip(names, slots, strict=True))
    ]
    text = _lineup(slots, names)
    entries = [[str(n), f"e{n}", f"user{n}", "10", "50", text] for n in (1, 2)]
    standings = parse_contest_standings(sport, [SALARY_HEADER, *pool], [STANDINGS_HEADER, *entries])

    (train,) = sections.build_train_clusters(standings)

    assert sorted((slot["slot"], slot["player_name"]) for slot in train["lineup"]) == sorted(
        zip(slots, names, strict=True)
    )


def test_lineup_is_left_out_when_a_slot_is_not_one_the_sport_declares() -> None:
    # The parser only splits on declared labels, so this guard is exercised with a hand-built lineup.
    slots = [SimpleNamespace(pos=pos, name=f"Athlete{n}") for n, pos in enumerate(("CPT", "FLEX", "UTIL"))]
    lineup = SimpleNamespace(lineup=slots, sport_obj=SOCShowdownSport)
    users = [SimpleNamespace(rank=n, pts=50, pmr=10, player_id=f"e{n}", salary=0, lineupobj=lineup) for n in (1, 2)]

    (train,) = sections.build_train_clusters(cast(ContestStandings, SimpleNamespace(users=users)))

    assert "lineup" not in train


_LINEUP = "sports.nba.contests[0].train_clusters[0].lineup"


@pytest.mark.parametrize(
    ("lineup", "violation"),
    [
        (None, f"{_LINEUP} has invalid type"),
        ([], f"{_LINEUP} must not be empty"),
        (["x"], f"{_LINEUP}[0] must be an object"),
        ([{"is_locked": True}], f"{_LINEUP}[0].slot is required"),
        ([{"slot": "G"}], f"{_LINEUP}[0].is_locked must be a boolean"),
        ([{"slot": "G", "is_locked": False}], f"{_LINEUP}[0].player_name is required"),
        (
            [{"slot": "G", "is_locked": True, "player_name": "A"}],
            f"{_LINEUP}[0].player_name is forbidden for locked slot",
        ),
        (
            [{"slot": "G", "is_locked": True, "player_key": "k"}],
            f"{_LINEUP}[0].player_key is forbidden for locked slot",
        ),
        ([{"slot": "G", "is_locked": True, "salary": 1}], f"{_LINEUP}[0].salary is forbidden for locked slot"),
    ],
)
def test_validator_rejects_a_bad_train_lineup(lineup: Any, violation: str) -> None:
    payload = _valid_envelope()
    payload["sports"]["nba"]["contests"][0]["train_clusters"] = [{"lineup": lineup}]

    assert validate_v3_envelope(payload) == [violation]
