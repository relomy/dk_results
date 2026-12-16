"""Solver port for lineup optimization and its PuLP/HiGHS adapter.

The ``LineupSolver`` port keeps the LP backend swappable: callers depend on the
protocol, not on PuLP. ``PulpHighsSolver`` solves with HiGHS through PuLP 4
(the ``highspy`` wheel), so no native solver install is needed on any platform.
No PuLP type crosses the boundary — the port speaks only ``Candidate``.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import pulp as pl

# LP variable names must be alphanumeric/underscore and may not lead with a
# digit; anything else is replaced generically so any key (e.g. a digit-leading
# DST name like "49ers ") solves without a per-team hack.
_INVALID_LP_NAME_CHARS = re.compile(r"[^A-Za-z0-9_]")


@dataclass(frozen=True)
class Candidate:
    """One way to draft a person: into ``slot`` at ``salary`` for ``points``.

    A person may have several candidates (one per eligible slot); the solver
    picks at most one per ``person``.
    """

    person: str
    slot: str
    salary: int
    points: float


class LineupSolver(Protocol):
    """Port: solve a slate of candidates into a lineup, or ``None`` if infeasible."""

    def solve(
        self,
        candidates: Sequence[Candidate],
        positions: tuple[str, ...],
        salary_cap: int,
    ) -> list[Candidate] | None: ...


def _sanitize_variable_name(person: str, slot: str, index: int) -> str:
    """Return a valid, unique LP variable name derived from a person and slot."""
    cleaned = _INVALID_LP_NAME_CHARS.sub("_", f"{person}_{slot}")
    if not cleaned or cleaned[0].isdigit():
        cleaned = f"x_{cleaned}"
    # The index keeps names unique after sanitization collapses distinct keys.
    return f"{cleaned}_{index}"


class PulpHighsSolver:
    """``LineupSolver`` backed by HiGHS through PuLP."""

    def solve(
        self,
        candidates: Sequence[Candidate],
        positions: tuple[str, ...],
        salary_cap: int,
    ) -> list[Candidate] | None:
        prob = pl.LpProblem("DraftKings_Lineup_Optimization", pl.LpMaximize)
        pairs = self._create_decision_variables(prob, candidates)
        self._define_objective_and_budget(prob, pairs, salary_cap)
        self._define_person_constraints(prob, pairs)
        self._define_position_constraints(prob, pairs, positions)

        stats = prob.solve(pl.HiGHS(msg=False))
        return self._extract_lineup(stats.status, pairs)

    def _create_decision_variables(
        self, prob: pl.LpProblem, candidates: Sequence[Candidate]
    ) -> list[tuple[Candidate, pl.LpVariable]]:
        return [
            (c, prob.add_variable(_sanitize_variable_name(c.person, c.slot, i), 0, 1, pl.LpInteger))
            for i, c in enumerate(candidates)
        ]

    def _define_objective_and_budget(
        self, prob: pl.LpProblem, pairs: list[tuple[Candidate, pl.LpVariable]], salary_cap: int
    ) -> None:
        prob += (pl.lpSum(c.points * v for c, v in pairs), "Total Points")
        prob += (pl.lpSum(c.salary * v for c, v in pairs) <= salary_cap, "Budget Constraint")

    def _extract_lineup(
        self, status: pl.LpSolveStatus, pairs: list[tuple[Candidate, pl.LpVariable]]
    ) -> list[Candidate] | None:
        if status != pl.LpSolveStatus.Optimal:
            return None
        # The solver returns binary values as floats (e.g. 0.9999999998), so test
        # with a tolerance rather than exact equality; None (unset) counts as not chosen.
        return [c for c, v in pairs if (v.value() or 0) > 0.5]

    def _define_person_constraints(self, prob: pl.LpProblem, pairs: list[tuple[Candidate, pl.LpVariable]]) -> None:
        by_person: defaultdict[str, list[pl.LpVariable]] = defaultdict(list)
        for c, v in pairs:
            by_person[c.person].append(v)
        for person, person_vars in by_person.items():
            prob += (pl.lpSum(person_vars) <= 1, f"Only one slot for {person}")

    def _define_position_constraints(
        self,
        prob: pl.LpProblem,
        pairs: list[tuple[Candidate, pl.LpVariable]],
        positions: tuple[str, ...],
    ) -> None:
        for slot in dict.fromkeys(positions):
            prob += (
                pl.lpSum(v for c, v in pairs if c.slot == slot) == positions.count(slot),
                f"Position count {slot}",
            )
