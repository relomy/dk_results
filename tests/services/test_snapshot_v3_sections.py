"""Focused unit tests for the pure snapshot-v3 section builders."""

import hashlib
from types import SimpleNamespace

import pytest

from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import NBAShowdownSport
from dk_results.services.snapshot_v3 import sections


def _user(**kwargs):
    base = {"rank": None, "pts": None, "pmr": None, "player_id": None, "name": None, "salary": 0, "lineupobj": None}
    base.update(kwargs)
    return SimpleNamespace(**base)


def _player(**kwargs):
    base = {
        "name": "",
        "pos": "",
        "roster_pos": (),
        "salary": 0,
        "team_abbv": "",
        "game_info": "",
        "matchup_info": "",
        "draftable_id": None,
        "ownership": 0.0,
        "captain_ownership": None,
        "fpts": 0.0,
        "value": 0.0,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def _salary_player(*, draftable_id: str, roster_pos: str) -> Player:
    return Player("Player A", roster_pos, roster_pos, 6000, "SAS@BOS", "SAS", draftable_id=draftable_id)


def _results(**kwargs):
    base = {
        "users": [],
        "players": {},
        "min_rank": 0,
        "min_cash_pts": 0.0,
        "non_cashing_users": 0,
        "non_cashing_players": {},
        "non_cashing_avg_pmr": None,
        "slot_listings": SlotListings(),
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_build_standings_rows_sorts_by_rank_and_marks_points_cashing() -> None:
    results = _results(
        min_rank=1,
        min_cash_pts=100.0,
        users=[
            _user(rank="2", pts="90", pmr="0", player_id="e2", name="below"),
            _user(rank="1", pts="120", pmr="10", player_id="e1", name="above"),
        ],
    )

    rows = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry={},
        vip_lookup=set(),
        vip_points_by_entry={},
    )

    assert [row["entry_key"] for row in rows] == ["e1", "e2"]
    assert rows[0]["is_cashing"] is True  # 120 >= 100 cutoff
    assert rows[1]["is_cashing"] is False  # 90 < 100 cutoff
    assert rows[0]["rank"] == 1  # numeric-parsed


def test_build_standings_rows_payout_cents_drives_cashing_over_points() -> None:
    # No points cutoff (min_rank == 0), so payout_cents decides cashing.
    results = _results(users=[_user(rank="5", pts="10", pmr="0", player_id="e1", name="paid")])

    rows = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry={"e1": 250},
        vip_lookup=set(),
        vip_points_by_entry={},
    )

    assert rows[0]["payout_cents"] == 250
    assert rows[0]["is_cashing"] is True


def test_build_standings_rows_vip_points_drive_cashing_over_cutoff() -> None:
    results = _results(
        min_rank=1,
        min_cash_pts=100.0,
        users=[_user(rank="5", pts="10", pmr="0", player_id="e1", name="vip-user")],
    )

    rows = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry={},
        vip_lookup={"vip-user"},
        vip_points_by_entry={"e1": 150.0},
    )

    assert rows[0]["is_vip"] is True
    assert rows[0]["is_cashing"] is True  # 150 vip points >= 100 cutoff, despite pts=10


def test_build_standings_rows_vip_points_below_cutoff_not_cashing() -> None:
    results = _results(
        min_rank=1,
        min_cash_pts=100.0,
        users=[_user(rank="5", pts="200", pmr="0", player_id="e1", name="vip-user")],
    )

    rows = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry={},
        vip_lookup={"vip-user"},
        vip_points_by_entry={"e1": 50.0},
    )

    assert rows[0]["is_cashing"] is False  # vip points (50) below cutoff wins over pts (200)


def test_build_standings_rows_no_signal_defaults_to_not_cashing() -> None:
    # No payout, no points cutoff (min_rank == 0), not a VIP: falls through to False.
    results = _results(users=[_user(rank="5", pts="200", pmr="0", player_id="e1", name="plain")])

    rows = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry={},
        vip_lookup=set(),
        vip_points_by_entry={},
    )

    assert rows[0]["is_cashing"] is False


def test_build_standings_rows_computes_ownership_remaining_from_lineupobj() -> None:
    lineupobj = SimpleNamespace(lineup=[SimpleNamespace(game_info="Live", ownership=0.2)])
    results = _results(users=[_user(rank="1", pts="100", pmr="0", player_id="e1", name="u1", lineupobj=lineupobj)])

    rows = sections.build_standings_rows(
        results,
        leaderboard_payout_by_entry={},
        vip_lookup=set(),
        vip_points_by_entry={},
    )

    assert rows[0]["ownership_remaining_total_pct"] == 20.0


def test_build_standings_rows_ownership_remaining_uses_game_status_classifier() -> None:
    slots = [
        SimpleNamespace(game_info="Final", ownership=0.10),
        SimpleNamespace(game_info="Postponed", ownership=0.20),
        SimpleNamespace(game_info="Canceled", ownership=0.30),
        SimpleNamespace(game_info="Delayed", ownership=0.01),
        SimpleNamespace(game_info="Suspended", ownership=0.02),
        SimpleNamespace(game_info="In-Progress", ownership=0.04),
        SimpleNamespace(game_info="BOS@LAL 10:00PM ET", ownership=0.08),
    ]
    results = _results(
        users=[_user(rank="1", pts="1", pmr="0", player_id="e1", name="u1", lineupobj=SimpleNamespace(lineup=slots))]
    )

    rows = sections.build_standings_rows(
        results, leaderboard_payout_by_entry={}, vip_lookup=set(), vip_points_by_entry={}
    )

    assert rows[0]["ownership_remaining_total_pct"] == pytest.approx(15.0)


def test_build_players_sorts_by_position_then_name_then_salary() -> None:
    results = _results(
        players={
            "b": _player(name="Bravo", pos="PG", salary=7000, ownership=0.25),
            "a": _player(name="Alpha", pos="PG", salary=5000, ownership=0.10),
            "c": _player(name="Charlie", pos="SG", salary=6000, ownership=0.30),
        }
    )

    players = sections.build_players(results)

    assert [p["name"] for p in players] == ["Alpha", "Bravo", "Charlie"]
    assert players[0]["ownership_pct"] == 10.0  # 0.10 * 100


def test_build_top_remaining_players_percentages_and_cap() -> None:
    results = _results(
        non_cashing_users=4,
        non_cashing_players={f"P{i}": i for i in range(1, 13)},
    )

    top = sections.build_top_remaining_players(results)

    assert len(top) == 10  # capped
    # highest count first: P12 -> 12/4 * 100 = 300
    assert top[0] == {"player_name": "P12", "ownership_remaining_pct": 300.0}


def test_build_top_remaining_players_empty_when_no_non_cashing_users() -> None:
    assert sections.build_top_remaining_players(_results(non_cashing_users=0)) == []


def test_build_watchlist_orders_by_remaining_ownership_and_skips_non_numeric() -> None:
    full_standings = [
        {"entry_key": "e1", "username": "low", "ownership_remaining_total_pct": 10.0, "rank": 3, "points": 1, "pmr": 1},
        {
            "entry_key": "e2",
            "username": "high",
            "ownership_remaining_total_pct": 90.0,
            "rank": 1,
            "points": 2,
            "pmr": 2,
        },
        {
            "entry_key": "e3",
            "username": "none",
            "ownership_remaining_total_pct": None,
            "rank": 2,
            "points": 3,
            "pmr": 3,
        },
    ]

    watchlist = sections.build_watchlist(full_standings)

    assert [row["entry_key"] for row in watchlist] == ["e2", "e1"]  # e3 skipped (non-numeric)
    assert watchlist[0]["display_name"] == "high"


def test_build_cash_line_reports_the_cutoff_rank_and_points() -> None:
    cash_line = sections.build_cash_line(_results(min_rank=1, min_cash_pts=100.0))

    assert cash_line["rank"] == 1
    assert cash_line["points"] == 100.0


def test_build_cash_line_none_when_min_rank_zero() -> None:
    cash_line = sections.build_cash_line(_results(min_rank=0))
    assert cash_line["rank"] is None
    assert cash_line["points"] is None


def test_build_train_clusters_groups_shared_lineups_and_drops_singletons() -> None:
    results = _results(
        users=[
            _user(rank=1, pts=100, pmr=5, player_id="e1", name="a", salary=30000),
            _user(rank=2, pts=100, pmr=5, player_id="e2", name="b", salary=25000),  # same pts/pmr -> cluster
            _user(rank=3, pts=50, pmr=5, player_id="e3", name="c", salary=20000),  # singleton -> dropped
        ]
    )

    clusters = sections.build_train_clusters(results)

    assert len(clusters) == 1
    assert clusters[0]["user_count"] == 2
    assert clusters[0]["entry_keys"] == ["e1", "e2"]
    assert clusters[0]["points"] == 100.0


def test_build_train_clusters_ignores_users_above_salary_limit() -> None:
    results = _results(
        users=[
            _user(rank=1, pts=100, pmr=5, player_id="e1", name="a", salary=45000),
            _user(rank=2, pts=100, pmr=5, player_id="e2", name="b", salary=48000),
        ]
    )

    assert sections.build_train_clusters(results) == []


def test_build_train_clusters_excludes_over_limit_user_sharing_points_and_pmr() -> None:
    def lineup(name: str):
        return SimpleNamespace(lineup=[SimpleNamespace(name=name, pos="G")])

    results = _results(
        users=[
            _user(rank=1, pts=100, pmr=5, player_id="over", name="o", salary=45000, lineupobj=lineup("OverPlayer")),
            _user(rank=2, pts=100, pmr=5, player_id="e1", name="a", salary=30000, lineupobj=lineup("InPlayer")),
            _user(rank=3, pts=100, pmr=5, player_id="e2", name="b", salary=25000, lineupobj=lineup("InPlayer")),
        ]
    )

    clusters = sections.build_train_clusters(results)

    assert len(clusters) == 1
    assert clusters[0]["entry_keys"] == ["e1", "e2"]
    assert len(clusters[0]["entry_keys"]) == clusters[0]["user_count"]
    assert clusters[0]["lineup_signature"] == "InPlayer"


def _showdown_results(slot_listings: SlotListings):
    """The pool row of ``showdown_slot_listings``' player, priced and keyed as its UTIL listing."""
    player = _player(name="Player A", pos="F", salary=6000, ownership=0.1, draftable_id="200")
    return _results(players={"Player A": player}, slot_listings=slot_listings)


def test_build_players_adds_unmultiplied_captain_facts_to_the_pool_row(showdown_slot_listings) -> None:
    results = _showdown_results(showdown_slot_listings)
    captain_only_facts = {
        "100": {"stats_text": "30 pts", "time_remaining_minutes": 12.0, "rt_projection": 55.0, "value_icon": "up"}
    }

    row = sections.build_players(results, scorecard_facts=captain_only_facts)[0]

    assert row["stats_text"] == "30 pts"
    assert row["time_remaining_minutes"] == 12.0
    assert "rt_projection" not in row
    assert "value_icon" not in row


def test_build_players_util_facts_win_over_captain_facts(showdown_slot_listings) -> None:
    results = _showdown_results(showdown_slot_listings)
    facts = {
        "100": {"stats_text": "captain text", "time_remaining_minutes": 12.0},
        "200": {"stats_text": "util text", "rt_projection": 30.0},
    }

    row = sections.build_players(results, scorecard_facts=facts)[0]

    assert row["stats_text"] == "util text"
    assert row["time_remaining_minutes"] == 12.0
    assert row["rt_projection"] == 30.0


def _showdown_salary_captain_first() -> list[list[str]]:
    """A synthetic Showdown salary file listing each player's Captain row before its FLEX row, as DraftKings does."""
    header = ["Position", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"]
    return [
        header,
        ["F", "Alpha Example", "100", "CPT", "12000", "In Progress", "AAA"],
        ["F", "Alpha Example", "200", "FLEX", "8000", "In Progress", "AAA"],
    ]


def test_build_players_joins_a_flex_held_showdown_players_facts_onto_its_pool_row() -> None:
    standings = parse_contest_standings(NBAShowdownSport, _showdown_salary_captain_first(), [["Rank", "EntryId"]])
    facts = {"200": {"stats_text": "30 pts", "rt_projection": 30.0}}

    (row,) = sections.build_players(standings, scorecard_facts=facts)

    assert (row["salary"], row["stats_text"], row["rt_projection"]) == (8000, "30 pts", 30.0)


def test_build_train_clusters_gives_same_lineup_clusters_distinct_stable_ids() -> None:
    def clusters_for(users):
        return {min(c["entry_keys"]): c["cluster_id"] for c in sections.build_train_clusters(_results(users=users))}

    low = [
        _user(rank=1, pts=100, pmr=5, player_id="e1", name="a", salary=30000),
        _user(rank=2, pts=100, pmr=5, player_id="e2", name="b", salary=30000),
    ]
    high = [
        _user(rank=3, pts=90, pmr=6, player_id="e0", name="c", salary=30000),
        _user(rank=4, pts=90, pmr=6, player_id="e9", name="d", salary=30000),
    ]
    ids = clusters_for(low + high)
    assert ids["e0"] != ids["e1"]
    clusters = {min(c["entry_keys"]): c for c in sections.build_train_clusters(_results(users=low + high))}
    signature = clusters["e0"]["lineup_signature"]
    # The smallest entry key keeps the bare id; the other cluster hashes its signature with its smallest entry key.
    assert ids["e0"] == hashlib.sha1(signature.encode()).hexdigest()[:12]
    assert ids["e1"] == hashlib.sha1(f"{clusters['e1']['lineup_signature']}|e1".encode()).hexdigest()[:12]
    # Reordering the standings or changing ranks does not move the ids.
    assert clusters_for(high + low) == ids
    swapped = [_user(rank=9, pts=100, pmr=5, player_id="e1", name="a", salary=30000), low[1]]
    assert clusters_for(swapped + high) == ids


def test_build_players_joins_a_classic_secondary_slot_players_facts_by_name() -> None:
    results = _results(players={"Player A": _player(name="Player A", pos="RB", salary=6000, draftable_id="200")})
    by_name = {"Player A": {"stats_text": "30 pts", "rt_projection": 30.0, "value_icon": "fire"}}

    (row,) = sections.build_players(
        results, scorecard_facts={"999": {"stats_text": "x"}}, scorecard_facts_by_name=by_name
    )

    assert (row["stats_text"], row["rt_projection"], row["value_icon"]) == ("30 pts", 30.0, "fire")


def test_build_players_omits_name_facts_for_an_unheld_classic_player() -> None:
    results = _results(players={"Player A": _player(name="Player A", pos="RB", salary=6000, draftable_id="200")})

    (row,) = sections.build_players(results, scorecard_facts_by_name={"Someone Else": {"stats_text": "x"}})

    assert "stats_text" not in row


def test_build_players_ignores_name_facts_for_showdown(showdown_slot_listings) -> None:
    results = _showdown_results(showdown_slot_listings)

    (row,) = sections.build_players(results, scorecard_facts_by_name={"Player A": {"rt_projection": 55.0}})

    assert "rt_projection" not in row


def test_build_players_fills_draftable_id_facts_from_name_facts_field_by_field() -> None:
    results = _results(players={"Player A": _player(name="Player A", pos="RB", salary=6000, draftable_id="200")})
    by_name = {"Player A": {"stats_text": "by name", "rt_projection": 30.0}}

    (row,) = sections.build_players(
        results, scorecard_facts={"200": {"stats_text": "by id"}}, scorecard_facts_by_name=by_name
    )

    assert row["stats_text"] == "by id"
    assert row["rt_projection"] == 30.0


def test_build_players_omits_name_facts_for_a_name_the_salary_file_lists_twice() -> None:
    listings = SlotListings.from_players(
        _salary_player(draftable_id=draftable_id, roster_pos="QB") for draftable_id in ("200", "300")
    )
    results = _results(
        players={"Player A": _player(name="Player A", pos="QB", salary=6000, draftable_id="300")},
        slot_listings=listings,
    )

    (row,) = sections.build_players(results, scorecard_facts_by_name={"Player A": {"stats_text": "x"}})

    assert "stats_text" not in row
