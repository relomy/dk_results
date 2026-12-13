"""Leaderboard payouts, and the standings limit and VIP points on the collected bundle."""

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import _fetch_leaderboard_payouts, collect_snapshot
from tests.services.conftest import STANDINGS_HEADER


def test_fetch_leaderboard_payouts_maps_entries(make_dk) -> None:
    dk = make_dk(leaderboard={"leaderBoard": [{"entryKey": "e1", "winningValue": "1.00"}]})
    assert _fetch_leaderboard_payouts(dk, 5) == {"e1": 100}


def test_fetch_leaderboard_payouts_reads_real_envelope_and_ignores_legacy_keys(make_dk) -> None:
    real = {
        "leader": {"entryKey": "lead", "winningValue": 10},
        "leaderBoard": [
            {"entryKey": "5234772200", "winningValue": 10, "winnings": [{"value": 10, "description": "Cash"}]},
            {"entryKey": "5234800223", "winningValue": 4.28, "winnings": [{"value": 4.28, "description": "Cash"}]},
            {"entryKey": "5234800224", "winningValue": 0},
        ],
    }
    assert _fetch_leaderboard_payouts(make_dk(leaderboard=real), 5) == {
        "5234772200": 1000,
        "5234800223": 428,
        "5234800224": 0,
    }
    legacy = {"contestStandings": [{"entryKey": "e1", "winningValue": "1.00"}]}
    assert _fetch_leaderboard_payouts(make_dk(leaderboard=legacy), 5) == {}


def test_fetch_leaderboard_payouts_returns_empty_on_error(make_dk) -> None:
    class _Boom(make_dk):
        def get_leaderboard(self, contest_id, *, timeout=None):
            raise RuntimeError("unavailable")

    assert _fetch_leaderboard_payouts(_Boom(), 5) == {}


def test_fetch_leaderboard_payouts_returns_empty_when_payload_not_dict(make_dk) -> None:
    assert _fetch_leaderboard_payouts(make_dk(leaderboard=None), 5) == {}


def _collect(make_sources, make_dk, make_contest_db, *, entries, standings_limit=10, **dk_options) -> SourceBundle:
    """NBA contest 123, one paid position; ``entries`` are standings rows without the header."""
    row = ContestRow(
        dk_id=123, name="Contest", draft_group=8, positions_paid=1, start_date="2026-10-04", entry_fee=5, entries=5
    )
    dk = make_dk(
        standings_rows=[STANDINGS_HEADER, *entries],
        salary_rows=[["PG", "Alpha", "101", "PG", "9000", "In Progress", "BOS"]],
        **dk_options,
    )
    sources = make_sources(dk, make_contest_db(by_id=row), vips=["a", "b", "c"])
    return collect_snapshot(sport="NBA", contest_id=123, standings_limit=standings_limit, sources=sources)


def test_vip_points_prefer_the_lineup_then_fall_back_to_the_standings(make_sources, make_dk, make_contest_db) -> None:
    card = {"displayName": "Alpha", "rosterPosition": "PG"}
    entries = [
        ["1", "e0", "lead", "0", "50", ""],  # the cash line: 50 points
        # Two rows for one VIP entry: the fetched lineup takes the later row's 40 points.
        ["2", "e1", "a", "0", "60", ""],
        ["3", "e1", "a", "0", "40", ""],
        ["4", "e2", "b", "0", "", ""],  # no points anywhere
        ["5", "e3", "c", "0", "50", ""],  # no lineup: its Scorecard roster is empty
    ]
    paid = [("e1", "1.00"), ("e2", "1.00"), ("e3", "0")]

    bundle = _collect(
        make_sources,
        make_dk,
        make_contest_db,
        entries=entries,
        scorecards={"e1": [card], "e2": [card], "e3": []},
        leaderboard={"leaderBoard": [{"entryKey": key, "winningValue": value} for key, value in paid]},
    )

    assert [(row["entry_key"], row["is_cashing"]) for row in bundle.standings] == [
        ("e0", True),
        ("e1", False),  # the lineup's 40 is below the line, whatever the other row and the payout say
        ("e1", False),
        ("e2", True),  # no VIP points, so the payout decides
        ("e3", True),  # the standings' 50 reaches the line despite the zero payout
    ]


@pytest.mark.parametrize(("standings_limit", "kept"), [(3, 3), (0, 5)])
def test_standings_are_capped_at_the_limit_and_zero_keeps_them_all(
    make_sources, make_dk, make_contest_db, standings_limit, kept
) -> None:
    entries = [[str(rank), f"e{rank}", f"u{rank}", "0", "10", ""] for rank in range(1, 6)]

    bundle = _collect(make_sources, make_dk, make_contest_db, entries=entries, standings_limit=standings_limit)

    assert [row["entry_key"] for row in bundle.standings] == ["e1", "e2", "e3", "e4", "e5"][:kept]
