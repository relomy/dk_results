"""VIP lineups the real fetcher builds from standings rows and Scorecards survive collection."""

from dataclasses import replace

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope
from tests.services.conftest import STANDINGS_HEADER


def _scorecards(first_name: str = "Player A") -> list[dict]:
    """A held QB still playing, a finished RB and a locked UTIL slot, as DraftKings sends them."""
    return [
        {
            "rosterPosition": "QB",
            "displayName": first_name,
            "score": 20.0,
            "salary": 8000,
            "percentDrafted": 12.5,
            "timeRemaining": "45",
            "projection": {"realTimeProjection": 21.0, "pregameProjection": 19.0},
        },
        {
            "rosterPosition": "RB",
            "displayName": "Player B",
            "score": 10.0,
            "salary": 7000,
            "percentDrafted": 8.0,
            "timeRemaining": "0",
            "projection": {"realTimeProjection": 0, "pregameProjection": 12.0},
        },
        {"rosterPosition": "UTIL", "displayName": "", "score": "", "timeRemaining": ""},
    ]


# (user, entry key, rank, points, pmr) of each VIP's standings row; the fetcher copies them onto its lineup.
_VIPUSER = ("vipuser", "e1", "5", 130.0, "120")


def _collect_typed_vip_bundle(
    make_sources,
    make_dk,
    make_contest_db,
    *,
    vips=(_VIPUSER,),
    first_name="Player A",
    extra_rows=(),
    standings_limit=None,
) -> SourceBundle:
    vip_rows = [[rank, entry_key, user, pmr, points, ""] for user, entry_key, rank, points, pmr in vips]
    # The leaderboard pays e1 nothing: only the VIP-points lookup can mark the VIP cashing.
    leaderboard = {"leaderBoard": [{"entryKey": "e1", "winningValue": "0"}]}
    dk = make_dk(
        standings_rows=[STANDINGS_HEADER, *vip_rows, *extra_rows],
        scorecards={entry_key: _scorecards(first_name) for _user, entry_key, *_ in vips},
        leaderboard=leaderboard,
    )
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=8,
        positions_paid=10,
        start_date="2026-01-04",
        entry_fee=5,
        entries=100,
    )
    sources = make_sources(dk, make_contest_db(by_id=row), vips=[user for user, *_ in vips])

    kwargs = {} if standings_limit is None else {"standings_limit": standings_limit}
    return collect_snapshot(sport="NBA", contest_id=321, sources=sources, **kwargs)


def test_collect_snapshot_keeps_typed_vip_lineups_from_the_fetcher(make_sources, make_dk, make_contest_db) -> None:
    bundle = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db)

    assert len(bundle.vip_lineups) == 1
    vip = bundle.vip_lineups[0]
    assert (vip["display_name"], vip["entry_key"], vip["vip_entry_key"]) == ("vipuser", "e1", "e1")
    assert (vip["rank"], vip["points"], vip["pmr"]) == (5, 130.0, 120.0)
    assert "pts" not in vip


def test_collect_snapshot_orders_vip_lineups_by_rank_then_vip_entry_key(make_sources, make_dk, make_contest_db) -> None:
    # The fetcher returns lineups in worker-thread completion order.
    vips = [
        ("slowpoke", "e9", "12", 130.0, "120"),
        ("unranked", "e0", "", 130.0, "120"),
        ("tiedlate", "e5", "3", 130.0, "120"),
        ("tiedearly", "e2", "3", 130.0, "120"),
    ]
    bundle = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db, vips=vips)

    assert [vip["vip_entry_key"] for vip in bundle.vip_lineups] == ["e2", "e5", "e9", "e0"]


def test_collect_snapshot_typed_vip_lineup_slots_carry_salary_and_live_state(
    make_sources, make_dk, make_contest_db
) -> None:
    bundle = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db)

    slots = {slot["player_name"]: slot for slot in bundle.vip_lineups[0]["players_live"]}
    assert (slots["Player A"]["slot"], slots["Player A"]["salary"], slots["Player A"]["is_live"]) == (
        "QB",
        8000,
        True,
    )
    assert slots["Player A"]["player_key"]
    assert (slots["Player B"]["slot"], slots["Player B"]["salary"], slots["Player B"]["is_live"]) == (
        "RB",
        7000,
        False,
    )


def test_collect_snapshot_typed_vip_lineup_locked_slot_omits_player_details(
    make_sources, make_dk, make_contest_db
) -> None:
    bundle = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db)

    locked = bundle.vip_lineups[0]["players_live"][2]
    assert locked == {"slot": "UTIL", "player_name": "LOCKED 🔒", "is_locked": True}


def test_collect_snapshot_vip_points_lookup_sees_typed_vip_lineup(make_sources, make_dk, make_contest_db) -> None:
    bundle = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db)

    # the VIP-points lookup sees the lineup's 130.0 (>= the 130 cutoff), not the leaderboard's zero payout
    assert bundle.standings[0]["is_cashing"] is True


def test_typed_vip_lineup_reaches_validated_snapshot_envelope(make_sources, make_dk, make_contest_db) -> None:
    bundle = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db)
    bundle = replace(bundle, state="live", prize_pool_cents=100000)

    envelope = build_snapshot_v3_envelope(
        {"NBA": 321},
        generated_at="2026-10-04T12:00:00Z",
        collector=lambda **_: bundle,
    )
    vip = envelope["sports"]["nba"]["contests"][0]["vip_lineups"][0]

    assert (vip["vip_entry_key"], vip["entry_key"], vip["rank"], vip["points"]) == ("e1", "e1", 5, 130.0)
    assert [slot["slot"] for slot in vip["players_live"]] == ["QB", "RB", "UTIL"]
    assert vip["players_live"][2] == {"slot": "UTIL", "player_name": "LOCKED 🔒", "is_locked": True}
    assert envelope["sports"]["nba"]["contests"][0]["standings"][0]["is_cashing"] is True


def _collect_vip_below_standings_limit(make_sources, make_dk, make_contest_db) -> SourceBundle:
    # Prod-shaped: a VIP ranked far below the standings cut, and DraftKings' padded defense name.
    bundle = _collect_typed_vip_bundle(
        make_sources,
        make_dk,
        make_contest_db,
        vips=[("vipuser", "e1", "879", 28.64, "390")],
        first_name="Rams ",
        extra_rows=[["1", "e0", "leader", "0", "200.0", ""]],
        standings_limit=1,
    )
    return replace(bundle, state="live", prize_pool_cents=100000)


def test_vip_below_standings_limit_emits_numeric_rank_points_and_pmr(make_sources, make_dk, make_contest_db) -> None:
    bundle = _collect_vip_below_standings_limit(make_sources, make_dk, make_contest_db)
    envelope = build_snapshot_v3_envelope(
        {"NBA": 321}, generated_at="2026-10-04T12:00:00Z", collector=lambda **_: bundle
    )
    contest = envelope["sports"]["nba"]["contests"][0]

    assert [row["entry_key"] for row in contest["standings"]] == ["e0"]
    (vip,) = contest["vip_lineups"]
    assert (vip["rank"], vip["points"], vip["pmr"]) == (879, 28.64, 390.0)
    assert type(vip["rank"]) is int
    assert [row["entry_key"] for row in contest["metrics"]["distance_to_cash"]["per_vip"]] == ["e1"]


def test_vip_lineup_player_names_are_trimmed(make_sources, make_dk, make_contest_db) -> None:
    bundle = _collect_vip_below_standings_limit(make_sources, make_dk, make_contest_db)

    names = [slot["player_name"] for slot in bundle.vip_lineups[0]["players_live"]]
    assert names == ["Rams", "Player B", "LOCKED 🔒"]


@pytest.mark.parametrize(
    ("rank", "pts", "pmr"),
    [("", None, "n/a"), (None, "", None)],
)
def test_unparseable_vip_figures_are_omitted_not_null(make_sources, make_dk, make_contest_db, rank, pts, pmr) -> None:
    # csv writes None as an empty cell
    vips = [("vipuser", "e1", rank, pts, pmr)]
    vip = _collect_typed_vip_bundle(make_sources, make_dk, make_contest_db, vips=vips).vip_lineups[0]

    assert not {"rank", "points", "pmr", "pts"} & vip.keys()
