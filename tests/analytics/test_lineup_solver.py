"""Tests for the ``PulpHighsSolver`` adapter behind the ``LineupSolver`` port."""

from dk_results.analytics.lineup_solver import Assignment, PulpHighsSolver
from dk_results.domain.player import Player


def _player(name: str, roster_pos: str, salary: int, fpts: float) -> Player:
    player = Player(
        name=name,
        pos="",
        roster_pos_raw=roster_pos,
        salary_raw=salary,
        game_info="Final",
        team_abbv="TM",
    )
    player.fpts = fpts
    return player


def _slate() -> dict[str, Player]:
    return {
        "QB1": _player("QB One", "QB", 5000, 20.0),
        "RB1": _player("RB One", "RB/FLEX", 5000, 15.0),
        "RB2": _player("RB Two", "RB/FLEX", 4000, 10.0),
        "49ers ": _player("49ers ", "DST", 3000, 5.0),
    }


def test_solve_places_multi_position_player_in_secondary_slot() -> None:
    players = {
        "QB1": _player("QB One", "QB", 5000, 30.0),
        "QB2": _player("QB Two", "QB", 5000, 25.0),
        "RB1": _player("RB One", "RB", 5000, 20.0),
        "RB2": _player("RB Two", "RB/FLEX", 4000, 10.0),
    }

    assignments = PulpHighsSolver().solve(players, ("QB", "RB", "FLEX"), salary_cap=50000)

    # RB1 holds only RB, so RB2 fills FLEX through its own (player, FLEX) slot;
    # QB2 outscores RB2 but has no FLEX slot, so it stays out.
    assert assignments is not None
    assert set(assignments) == {
        Assignment("QB1", "QB"),
        Assignment("RB1", "RB"),
        Assignment("RB2", "FLEX"),
    }


def test_solve_assigns_digit_leading_key_with_spaces() -> None:
    players = {"49ers ": _player("49ers ", "DST", 3000, 5.0)}

    # "49ers " is not a valid LP name as-is; the solver must sanitize it to solve.
    assignments = PulpHighsSolver().solve(players, ("DST",), salary_cap=50000)

    assert assignments == [Assignment("49ers ", "DST")]


def test_solve_returns_optimal_assignments_for_feasible_slate() -> None:
    players = _slate()
    positions = ("QB", "RB", "FLEX", "DST")

    assignments = PulpHighsSolver().solve(players, positions, salary_cap=50000)

    assert assignments is not None
    assert all(isinstance(a, Assignment) for a in assignments)
    assert sorted(a.slot for a in assignments) == sorted(positions)
    # Objective: every player fits under the cap, so all are selected.
    assert {a.player_key for a in assignments} == set(players)


def test_solve_returns_none_when_infeasible() -> None:
    players = _slate()
    positions = ("QB", "RB", "FLEX", "DST")

    # Cap far below the cheapest valid lineup makes the problem infeasible.
    assignments = PulpHighsSolver().solve(players, positions, salary_cap=1)

    assert assignments is None
