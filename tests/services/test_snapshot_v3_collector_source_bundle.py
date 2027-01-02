"""The produced ``SourceBundle`` and the collector's VIP name-to-player-key mapping."""

from collections.abc import Sequence

import pytest

from dk_results.domain.sport import get_sport_choices
from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope
from tests.services.conftest import STANDINGS_HEADER

_POOL = [
    ["PG", "Alpha", "101", "PG", "9000", "In Progress", "BOS"],
    ["SG", "Bravo", "102", "SG", "8000", "Final", "BOS"],
]
_ALPHA_CARD = {"displayName": "Alpha", "rosterPosition": "PG", "score": "30", "draftableId": 101}


def _collect(
    make_sources, make_dk, make_contest_db, *, entries, scorecards, vips, standings_limit=10, pool=_POOL
) -> SourceBundle:
    """NBA contest 123 (1 paid position) over ``pool``; ``entries`` are standings rows without the header."""
    row = ContestRow(
        dk_id=123, name="Contest", draft_group=8, positions_paid=1, start_date="2026-10-04", entry_fee=5, entries=2
    )
    dk = make_dk(standings_rows=[STANDINGS_HEADER, *entries], salary_rows=pool, scorecards=scorecards)
    sources = make_sources(dk, make_contest_db(by_id=row), vips=vips)
    return collect_snapshot(sport="NBA", contest_id=123, standings_limit=standings_limit, sources=sources)


def _top_remaining_with_vip_slots(make_sources, make_dk, make_contest_db, *, positions) -> Sequence[dict]:
    """Top-remaining rows when each VIP holds "Dup" at one of ``positions`` and the pool has two such names."""
    pool = [
        ["PG", "Dup", "101", "PG", "9000", "In Progress", "BOS"],
        ["SG", "dup", "102", "SG", "8000", "In Progress", "MIA"],
    ]
    entries = [[str(rank), f"e{rank}", f"vip{rank}", "10", "50", ""] for rank in range(1, len(positions) + 1)]
    entries.append(["9", "e9", "rival", "10", "40", "PG Dup"])
    scorecards = {
        f"e{rank}": [{"displayName": "Dup", "rosterPosition": position}]
        for rank, position in enumerate(positions, start=1)
    }
    vips = [f"vip{rank}" for rank in range(1, len(positions) + 1)]
    bundle = _collect(
        make_sources, make_dk, make_contest_db, entries=entries, scorecards=scorecards, vips=vips, pool=pool
    )
    return bundle.top_remaining_players


def test_a_name_with_one_key_across_the_vip_slots_gives_that_key(make_sources, make_dk, make_contest_db) -> None:
    rows = _top_remaining_with_vip_slots(make_sources, make_dk, make_contest_db, positions=["PG"])

    assert rows == [{"player_name": "Dup", "player_key": "nba:dup:na:9000:pg", "ownership_remaining_pct": 100.0}]


def test_a_name_with_two_keys_across_the_vip_slots_gives_no_key(make_sources, make_dk, make_contest_db) -> None:
    # The slot's key carries its roster position, so the two VIPs disagree.
    rows = _top_remaining_with_vip_slots(make_sources, make_dk, make_contest_db, positions=["PG", "UTIL"])

    assert rows == [{"player_name": "Dup", "ownership_remaining_pct": 50.0}]


_TRAIN = {
    "cluster_id": "11336cf72c7e",
    "cluster_rule": "salary_remaining<=40000_and_same_points_pmr_lineup",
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


def _pool_row(name, position, salary, game_status) -> dict:
    return {
        "name": name,
        "player_key": f"nba:{name.lower()}:bos:{salary}:{position.lower()}",
        "position": position,
        "roster_positions": [position],
        "salary": salary,
        "team": "BOS",
        "game_status": game_status,
        "ownership_pct": 0.0,
        "fantasy_points": 0.0,
        "value": 0.0,
    }


def _watchlist_entry(rank, entry_key, username) -> dict:
    return {
        "entry_key": entry_key,
        "display_name": username,
        "ownership_remaining_pct": 0.0,
        "current_rank": rank,
        "current_points": 50.0,
        "pmr": 10.0,
    }


def test_collect_snapshot_returns_the_expected_source_bundle(make_sources, make_dk, make_contest_db) -> None:
    lineup = "PG Alpha SG Bravo"
    bundle = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=[["1", "e1", "vip1", "10", "50", lineup], ["2", "e2", "rival", "10", "50", lineup]],
        scorecards={"e1": [_ALPHA_CARD]},
        vips=["vip1"],
    )

    assert bundle == SourceBundle(
        sport="nba",
        draftkings_sport="NBA",
        contest_id="123",
        name="Contest",
        state="live",
        start_time="2026-10-04T04:00:00Z",  # a date with no offset is midnight in New York
        entry_fee_cents=500,
        prize_pool_cents=None,
        max_entries=2,
        max_entries_per_user=None,
        positions_paid=1,
        selection_reason={
            "mode": "explicit_id",
            "criteria": {"contest_id": "123"},
            "tie_breakers": ["entry_fee desc", "entries desc", "start_date desc", "dk_id desc"],
            "selected_from_candidate_count": 0,
        },
        cash_rank=1,
        cash_points=50.0,
        players=[_pool_row("Alpha", "PG", 9000, "In Progress"), _pool_row("Bravo", "SG", 8000, "Final")],
        # A VIP's remaining salary matches a rival holding the same lineup.
        standings=[
            _standings_row(1, "e1", "vip1", 33000, is_vip=True),
            _standings_row(2, "e2", "rival", 33000),
        ],
        vip_lineups=[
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
        ],
        train_clusters=[_TRAIN],
        watchlist_entries=[_watchlist_entry(1, "e1", "vip1"), _watchlist_entry(2, "e2", "rival")],
        # One ownership list, keyed like the pool; Bravo's game is over.
        top_remaining_players=[
            {"player_name": "Alpha", "player_key": "nba:alpha:bos:9000:pg", "ownership_remaining_pct": 100.0}
        ],
        field_remaining_pct=0.0,
        field_remaining_is_partial=False,
        vip_remaining_by_entry_key={"e1": 0.0},
        vip_remaining_is_partial_by_entry_key={"e1": False},
        avg_salary_per_player_remaining=9000.0,
        non_cashing_user_count=1,
        non_cashing_avg_pmr=10.0,
    )


def test_collect_snapshot_does_not_truncate_trains(make_sources, make_dk, make_contest_db) -> None:
    lineup = "PG Alpha SG Bravo"
    bundle = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=[["1", "e1", "u1", "10", "50", lineup], ["2", "e2", "u2", "10", "50", lineup]],
        scorecards={},
        vips=[],
        standings_limit=1,
    )

    assert [row["entry_key"] for row in bundle.standings] == ["e1"]
    assert bundle.train_clusters == [_TRAIN]  # e2 stays in its cluster though the standings cut dropped it


def test_collect_snapshot_marks_textual_live_status_as_live(make_sources, make_dk, make_contest_db) -> None:
    scorecards = {
        "e1": [
            {"displayName": "Player A", "rosterPosition": "PG", "score": "5", "timeRemaining": "In Progress"},
            {"displayName": "Player B", "rosterPosition": "SG", "score": "5", "timeRemaining": "Final"},
        ]
    }
    bundle = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=[["1", "e1", "vip1", "10", "50", ""]],
        scorecards=scorecards,
        vips=["vip1"],
    )
    players_live = bundle.vip_lineups[0]["players_live"]

    assert players_live[0]["player_name"] == "Player A"
    assert players_live[0]["is_live"] is True
    assert players_live[1]["player_name"] == "Player B"
    assert players_live[1]["is_live"] is False


_TALLY_SPORTS = ["NFL", "NFLShowdown", "NFLAfternoon", "NFLEarly", "CFB", "NBA", "NBAShowdown", "MLB"]


@pytest.mark.parametrize("sport_name", _TALLY_SPORTS)
def test_standings_of_every_tally_sport_reach_the_snapshot_tally_and_swing_players(
    sport_name, make_sources, make_dk, make_contest_db
) -> None:
    sport = next(s for s in get_sport_choices().values() if s.name == sport_name)
    first, second = sport.positions[0], sport.positions[1]
    pool = [
        [first, "Livex", "101", first, "9000", "In Progress", "BOS"],
        [second, "Donex", "102", second, "8000", "Final", "BOS"],
    ]
    entries = [
        ["1", "e1", "cashuser", "0", "50", f"{first} Livex"],
        ["2", "e2", "vipuser", "10", "40", f"{first} Livex {second} Donex"],
        ["3", "e3", "rival", "10", "30", f"{first} Livex {second} Donex"],
    ]
    row = ContestRow(
        dk_id=123,
        name="Contest",
        draft_group=8,
        positions_paid=1,
        start_date="2026-10-04",
        entry_fee=5,
        entries=3,
        contest_state="live",
        prize_pool=100,
        max_entries_per_user=1,
    )
    dk = make_dk(
        standings_rows=[STANDINGS_HEADER, *entries],
        salary_rows=pool,
        scorecards={"e2": [{"displayName": "Livex", "rosterPosition": first}]},
    )
    sources = make_sources(dk, make_contest_db(by_id=row), vips=["vipuser"])
    bundle = collect_snapshot(sport=sport_name, contest_id=123, standings_limit=10, sources=sources)

    envelope = build_snapshot_v3_envelope(
        {sport_name: 123}, generated_at="2026-10-04T12:00:00Z", producer_commit="0" * 40, collector=lambda **_: bundle
    )

    (payload,) = envelope["sports"].values()
    metrics = payload["contests"][0]["metrics"]
    assert metrics["non_cashing"]["top_remaining_players"] == [
        {"player_name": "Livex", "ownership_remaining_pct": 100.0}
    ]
    assert [row["player_name"] for row in metrics["threat"]["top_swing_players"]] == ["Livex"]
