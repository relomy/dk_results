"""Tests for the ``PulpHighsSolver`` adapter behind the ``LineupSolver`` port."""

from dk_results.analytics.lineup_solver import Candidate, PulpHighsSolver


def test_solve_picks_best_affordable_candidates_one_per_person() -> None:
    candidates = [
        Candidate("A", "CPT", 9000, 30.0),
        Candidate("A", "FLEX", 6000, 20.0),
        Candidate("B", "CPT", 7500, 24.0),
        Candidate("B", "FLEX", 5000, 16.0),
        Candidate("C", "FLEX", 4000, 10.0),
    ]

    lineup = PulpHighsSolver().solve(candidates, {"CPT": 1, "FLEX": 2}, salary_cap=20000)

    # A cannot fill both slots; A as CPT (9000) + B + C = 18000 scores 30+16+10.
    assert lineup is not None
    assert {(c.person, c.slot) for c in lineup} == {("A", "CPT"), ("B", "FLEX"), ("C", "FLEX")}


def test_solve_budget_uses_each_candidates_own_salary() -> None:
    candidates = [
        Candidate("A", "CPT", 12000, 30.0),
        Candidate("A", "FLEX", 8000, 20.0),
        Candidate("B", "FLEX", 8000, 10.0),
    ]

    lineup = PulpHighsSolver().solve(candidates, {"CPT": 1, "FLEX": 1}, salary_cap=19000)

    # A as CPT plus B costs 20000, over the cap; no other feasible fill exists.
    assert lineup is None


def test_solve_assigns_digit_leading_key_with_spaces() -> None:
    lineup = PulpHighsSolver().solve([Candidate("49ers ", "DST", 3000, 5.0)], {"DST": 1}, salary_cap=50000)

    assert lineup == [Candidate("49ers ", "DST", 3000, 5.0)]


def test_solve_returns_none_when_infeasible() -> None:
    candidates = [Candidate("QB1", "QB", 5000, 20.0), Candidate("D", "DST", 3000, 5.0)]

    assert PulpHighsSolver().solve(candidates, {"QB": 1, "DST": 1}, salary_cap=1) is None


def test_solve_picks_a_person_offered_as_captain_and_flex_at_most_once() -> None:
    # A is the best CPT and the best FLEX; filling both would score 30 + 20.
    candidates = [
        Candidate("A", "CPT", 9000, 30.0),
        Candidate("A", "FLEX", 6000, 20.0),
        Candidate("B", "FLEX", 5000, 12.0),
        Candidate("C", "FLEX", 4000, 3.0),
    ]

    lineup = PulpHighsSolver().solve(candidates, {"CPT": 1, "FLEX": 2}, salary_cap=50000)

    assert lineup is not None
    assert sorted((c.person, c.slot) for c in lineup) == [("A", "CPT"), ("B", "FLEX"), ("C", "FLEX")]
