"""Field remaining over the full standings, from standings rows parsed for real."""

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.collector import collect_snapshot
from tests.services.conftest import STANDINGS_HEADER


def _field_user(
    rank: int, entry_key: str, ownership: float | None, *, game_info: str = "Live", salary: int = 5000, name=None
) -> dict:
    """A standings entry whose lineup is one PG of its own owned ``ownership``; None leaves the lineup empty."""
    player = f"Player {entry_key}"
    return {
        "standings": [
            str(rank),
            entry_key,
            name or f"u{entry_key}",
            "0",
            "10",
            "" if ownership is None else f"PG {player}",
        ],
        "salary": ["PG", player, "", "PG", str(salary), game_info, "AAA"],
        "stats": ["", "", "", "", "", "", "", player, "PG", f"{(ownership or 0) * 100:g}%", "0"],
    }


def _collect_with_users(make_sources, make_contest_db, make_dk, users, *, standings_limit, vips=(), scorecards=None):
    row = ContestRow(
        dk_id=321, name="C", draft_group=8, positions_paid=10, start_date="2026-01-04", entry_fee=5, entries=100
    )
    dk = make_dk(
        standings_rows=[STANDINGS_HEADER, *(user["standings"] for user in users), *(user["stats"] for user in users)],
        salary_rows=[user["salary"] for user in users],
        scorecards=scorecards or {},
        leaderboard={},
    )
    return collect_snapshot(
        sport="NBA",
        contest_id=321,
        standings_limit=standings_limit,
        sources=make_sources(dk, make_contest_db(by_id=row), vips=vips),
    )


def test_field_remaining_is_the_mean_over_full_standings_before_truncation(
    make_sources, make_contest_db, make_dk
) -> None:
    users = [_field_user(1, "e1", 0.10), _field_user(2, "e2", 0.20), _field_user(3, "e3", 0.60)]

    bundle = _collect_with_users(make_sources, make_contest_db, make_dk, users, standings_limit=1)

    assert len(bundle.standings) == 1  # truncated
    assert bundle.field_remaining_pct == pytest.approx(30.0)  # not 10.0 from the kept row
    assert bundle.field_remaining_is_partial is False


def test_field_remaining_is_partial_exactly_when_a_row_has_no_resolvable_lineup(
    make_sources, make_contest_db, make_dk
) -> None:
    users = [_field_user(1, "e1", 0.10), _field_user(2, "e2", None), _field_user(3, "e3", 0.30)]

    bundle = _collect_with_users(make_sources, make_contest_db, make_dk, users, standings_limit=500)

    assert bundle.field_remaining_pct == pytest.approx(20.0)
    assert bundle.field_remaining_is_partial is True


def test_field_remaining_average_skips_a_row_with_null_ownership(make_sources, make_contest_db, make_dk) -> None:
    users = [_field_user(1, "e1", 0.10), _field_user(2, "e2", None), _field_user(3, "e3", 0.40)]

    bundle = _collect_with_users(make_sources, make_contest_db, make_dk, users, standings_limit=500)

    assert bundle.standings[1]["ownership_remaining_total_pct"] is None
    assert bundle.field_remaining_pct == pytest.approx(25.0)  # (10 + 40) / 2, not (10 + 0 + 40) / 3


def test_field_remaining_is_none_when_no_row_has_a_lineup(make_sources, make_contest_db, make_dk) -> None:
    bundle = _collect_with_users(
        make_sources, make_contest_db, make_dk, [_field_user(1, "e1", None)], standings_limit=500
    )

    assert bundle.field_remaining_pct is None


def test_vip_remaining_by_entry_key_covers_vips_ranked_below_the_standings_limit(
    make_sources, make_contest_db, make_dk
) -> None:
    users = [_field_user(1, "e1", 0.10), _field_user(2, "e2", 0.20), _field_user(3, "e3", 0.60, name="vip-user")]
    scorecards = {"e3": [{"displayName": "Player e3", "rosterPosition": "PG", "score": "10"}]}

    bundle = _collect_with_users(
        make_sources, make_contest_db, make_dk, users, standings_limit=1, vips=["vip-user"], scorecards=scorecards
    )

    assert [row["entry_key"] for row in bundle.standings] == ["e1"]  # the VIP's row was truncated away
    assert bundle.vip_remaining_by_entry_key == {"e3": pytest.approx(60.0)}


@pytest.mark.parametrize("game_info", ["Delayed", "Suspended"])
def test_delayed_and_suspended_players_count_toward_collector_remaining_metrics(
    make_sources, make_contest_db, make_dk, game_info
) -> None:
    users = [
        _field_user(1, "e1", 0.10, game_info="Final", salary=5000),
        _field_user(2, "e2", 0.30, game_info=game_info, salary=7000),
    ]

    bundle = _collect_with_users(make_sources, make_contest_db, make_dk, users, standings_limit=500)

    assert bundle.field_remaining_pct == pytest.approx(15.0)  # (0 + 30) / 2
    assert bundle.avg_salary_per_player_remaining == pytest.approx(7000.0)


@pytest.mark.parametrize("game_info", ["Postponed", "Cancelled"])
def test_postponed_and_cancelled_players_do_not_count_toward_collector_remaining_metrics(
    make_sources, make_contest_db, make_dk, game_info
) -> None:
    users = [
        _field_user(1, "e1", 0.10, game_info=game_info, salary=5000),
        _field_user(2, "e2", 0.30, game_info="Live", salary=7000),
    ]

    bundle = _collect_with_users(make_sources, make_contest_db, make_dk, users, standings_limit=500)

    assert bundle.field_remaining_pct == pytest.approx(15.0)  # (0 + 30) / 2
    assert bundle.avg_salary_per_player_remaining == pytest.approx(7000.0)
