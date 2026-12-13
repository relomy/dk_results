# Lineup optimization

Part of the [glossary](../../GLOSSARY.md); terms shared across areas live there.

**Optimizer**:
The orchestrator that solves for a single sport's optimal lineup behind a swappable **LineupSolver**. Module: `analytics/optimizer.py`.

**LineupSolver**:
The port the Optimizer solves behind, keeping the LP backend swappable; its PuLP adapter, `PulpHighsSolver`, solves with HiGHS through PuLP 4. See ADR-0004 and ADR-0019. Module: `analytics/lineup_solver.py`.

**Roster slot**:
One fillable position in a lineup. `Sport.positions` enumerates every slot with its multiplicity (NFL lists `RB` twice, Golf lists `G` six times) and is the **sole source of truth** for a lineup's required composition and size. A player may fill a slot only if that slot appears in the player's `roster_pos`, DraftKings' per-player slot eligibility; flex slots (`FLEX`, `G`, `F`, `UTIL`, `S-FLEX`) are ordinary slots. See ADR-0005.
_Avoid_: min/max position ranges (`positions_count` / `position_constraints`, an abandoned alternative model, retired in ADR-0005).

**Optimizer eligibility**:
Whether a sport's lineups are optimized (`Sport.allow_optimizer`). Opt-in: a sport is optimized only once its `positions` layout is confirmed against real DraftKings data, so an unverified sport never silently ships a wrong lineup. See ADR-0005.
