# The LineupSolver adapter solves with HiGHS through PuLP 4

Supersedes ADR-0004's backend choice; the `LineupSolver` port, `Assignment`, and
`SelectedPlayer` design it records stand unchanged.

The PuLP adapter behind the `LineupSolver` port is now `PulpHighsSolver`
(`analytics/lineup_solver.py`). It solves with **HiGHS** through PuLP 4's
`pl.HiGHS(msg=False)`, provided by the `pulp[highs]>=4.3.1` dependency and its
`highspy` wheel. ADR-0004 had already named HiGHS as the next backend behind the
same port.

PuLP 4 forced the move. It removes `PULP_CBC_CMD` and bundled CBC, and with them
the platform split of #252: native Homebrew CBC through `COIN_CMD` on macOS arm64
(PuLP 3's bundled CBC was x86_64 there), bundled CBC elsewhere, and a
`brew install cbc` step on macOS CI runners. `highspy` ships native wheels for
every platform we run on, including macOS arm64, so the adapter has no platform
logic and needs no external solver executable. The CI install step and README
setup instructions are gone.

PuLP 4 API changes the adapter follows:

- Decision variables are created on their problem with
  `prob.add_variable(name, 0, 1, pl.LpInteger)`, so `_create_decision_variables`
  takes the problem. A variable holds only a weak reference to its problem;
  callers keep the problem alive while they use its variables.
- Solve status comes from the return value of `prob.solve(...)`
  (`LpSolveStats.status`), compared with `pl.LpSolveStatus.Optimal`.

Optimal lineups are unchanged: every optimizer test, including the end-to-end
roster-size acceptance tests, passes with its expectations untouched. The tests
assert objective value and roster validity rather than one tie-broken roster, so
a different choice among equally optimal lineups is still a correct result.

Ported from `relomy/nba_sheet@dc8e54b`, which made the same move.

## Update: port takes candidates and slot counts (2026-12-15, issue #64)

The port is now `solve(candidates, slot_counts, salary_cap) -> list[Candidate] | None`. `Assignment` is gone: the solver receives `Candidate(person, slot, salary, points)` rows built by `build_slate` and a `slot_counts` mapping (slot to how many a lineup fills, from `Sport.positions`), and returns the chosen candidates, at most one per person. The backend (HiGHS through PuLP 4) is unchanged.

Candidates reach the solver in the salary file's eligibility order (`SlotListings.slots()`), so equally good lineups resolve the same way on every run. That order is the tie order. Tests do not pin tie-broken rosters: they assert the objective and roster validity, as above.
