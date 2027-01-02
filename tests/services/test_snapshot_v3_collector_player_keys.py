"""Player names and ``player_key`` on the collected bundle, for the odd names a salary CSV or Scorecard can carry."""

from typing import Any

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from tests.services.conftest import STANDINGS_HEADER


def _collect(make_sources, make_dk, make_contest_db, *, pool, scorecards: list[dict[str, Any]]) -> SourceBundle:
    """NBA contest 123, one paid position: a VIP holding ``scorecards`` leads a rival holding the pool's first PG."""
    first_name = pool[0][1].strip()
    entries = [["1", "e1", "vip1", "10", "50", ""], ["2", "e2", "rival", "10", "40", f"PG {first_name}"]]
    row = ContestRow(
        dk_id=123, name="Contest", draft_group=8, positions_paid=1, start_date="2026-10-04", entry_fee=5, entries=2
    )
    dk = make_dk(standings_rows=[STANDINGS_HEADER, *entries], salary_rows=pool, scorecards={"e1": scorecards})
    sources = make_sources(dk, make_contest_db(by_id=row), vips=["vip1"])
    return collect_snapshot(sport="NBA", contest_id=123, sources=sources)


def test_pool_names_are_trimmed_and_a_blank_name_gets_no_player_key(make_sources, make_dk, make_contest_db) -> None:
    pool = [
        ["PG", "Rams ", "101", "PG", "9000", "In Progress", "BOS"],
        ["SG", "", "102", "SG", "8000", "In Progress", "BOS"],
    ]

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=pool, scorecards=[])

    assert [(row["name"], row.get("player_key")) for row in bundle.players] == [
        ("Rams", "nba:rams:bos:9000:pg"),
        ("", None),
    ]
    assert bundle.top_remaining_players == [
        {"player_name": "Rams", "player_key": "nba:rams:bos:9000:pg", "ownership_remaining_pct": 100.0}
    ]


def test_an_ambiguous_pool_name_is_never_backfilled_from_the_pool(make_sources, make_dk, make_contest_db) -> None:
    # Two pool rows whose names differ only in case share one lookup name, so neither key is used for it.
    pool = [
        ["PG", "Dup", "101", "PG", "9000", "In Progress", "BOS"],
        ["SG", "dup", "102", "SG", "8000", "In Progress", "MIA"],
    ]
    card = {"displayName": "Dup", "rosterPosition": "PG", "timeRemaining": "10"}

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=pool, scorecards=[card])

    # The VIP slot gets its own composite key (no team), and the top-remaining row takes it from the slot.
    assert [slot["player_key"] for slot in bundle.vip_lineups[0]["players_live"]] == ["nba:dup:na:9000:pg"]
    assert bundle.top_remaining_players == [
        {"player_name": "Dup", "player_key": "nba:dup:na:9000:pg", "ownership_remaining_pct": 100.0}
    ]


def test_a_vip_slot_with_a_whitespace_name_is_dropped(make_sources, make_dk, make_contest_db) -> None:
    pool = [["PG", "Alpha", "101", "PG", "9000", "In Progress", "BOS"]]
    cards = [{"displayName": "  ", "rosterPosition": "F"}, {"displayName": "Cy", "rosterPosition": "UTIL"}]

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=pool, scorecards=cards)

    assert bundle.vip_lineups[0]["players_live"] == [
        {"slot": "UTIL", "player_name": "Cy", "player_key": "nba:cy:na:na:util", "is_live": False}
    ]


def test_an_accented_vip_name_gets_the_pool_players_key(make_sources, make_dk, make_contest_db) -> None:
    pool = [["C", "Nikola Jokic", "101", "C", "11800", "In Progress", "DEN"]]
    card = {"displayName": "Nikola Jokić", "rosterPosition": "C", "timeRemaining": "10"}

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=pool, scorecards=[card])

    assert [(slot["player_name"], slot["player_key"]) for slot in bundle.vip_lineups[0]["players_live"]] == [
        ("Nikola Jokić", "nba:nikola-jokic:den:11800:c")
    ]


def _two_luis_garcias(*slots: str) -> list[list[str]]:
    """Two players the salary file names alike once accents are stripped, each listed once per roster slot."""
    return [
        [slot, "Luis Garcia", f"{team}-{slot}", slot, salary, "In Progress", team]
        for team, salary in (("WAS", "5000"), ("HOU", "9000"))
        for slot in slots
    ]


@pytest.mark.parametrize("slots", [("PG",), ("CPT", "UTIL")], ids=["classic", "showdown"])
def test_an_accented_vip_name_two_players_share_gets_no_pool_key(
    make_sources, make_dk, make_contest_db, slots: tuple[str, ...]
) -> None:
    card = {"displayName": "Luis García", "rosterPosition": slots[-1], "timeRemaining": "10"}

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=_two_luis_garcias(*slots), scorecards=[card])

    assert [slot["player_key"] for slot in bundle.vip_lineups[0]["players_live"]] == [
        f"nba:luis-garc-a:na:9000:{slots[-1].lower()}"
    ]


def test_an_unaccented_vip_name_two_players_share_keeps_its_pool_key(make_sources, make_dk, make_contest_db) -> None:
    card = {"displayName": "Luis Garcia", "rosterPosition": "PG", "timeRemaining": "10"}

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=_two_luis_garcias("PG"), scorecards=[card])

    assert [slot["player_key"] for slot in bundle.vip_lineups[0]["players_live"]] == ["nba:luis-garcia:hou:9000:pg"]


def test_an_accented_showdown_name_of_one_player_gets_the_pool_key(make_sources, make_dk, make_contest_db) -> None:
    pool = [
        ["C", "Nikola Jokic", "101", "CPT", "17700", "In Progress", "DEN"],
        ["C", "Nikola Jokic", "102", "UTIL", "11800", "In Progress", "DEN"],
    ]
    card = {"displayName": "Nikola Jokić", "rosterPosition": "CPT", "timeRemaining": "10"}

    bundle = _collect(make_sources, make_dk, make_contest_db, pool=pool, scorecards=[card])

    assert [slot["player_key"] for slot in bundle.vip_lineups[0]["players_live"]] == ["nba:nikola-jokic:den:11800:c"]
