"""Solve for a sport's optimal lineup via an injectable ``LineupSolver``.

``Optimizer`` is an orchestrator: it hands the slate to a solver and pairs each
returned candidate with its ``Player``. It never mutates the caller's ``players``
dict nor the shared ``Player.pos`` — the assigned slot, its salary and its points
ride beside the player in a frozen ``SelectedPlayer``.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass

from dk_results.analytics.lineup_solver import LineupSolver, PulpHighsSolver
from dk_results.analytics.slate import build_slate
from dk_results.domain.player import Player
from dk_results.domain.points import points_per_thousand
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import Sport


@dataclass(frozen=True)
class SelectedPlayer:
    """A chosen player paired with the slot it fills and that slot's price and points."""

    player: Player
    slot: str
    salary: int
    points: float

    @property
    def value(self) -> float:
        """Points per $1000 of this slot's salary."""
        return points_per_thousand(self.points, self.salary)


class Optimizer:
    """Take a sport and dict of players and solve for the optimal lineup."""

    def __init__(
        self,
        sport_obj: Sport | type[Sport],
        players: dict[str, Player],
        logger: logging.Logger | None = None,
        solver: LineupSolver | None = None,
        slot_listings: SlotListings | None = None,
    ) -> None:
        self.logger = logger or logging.getLogger(__name__)
        self.sport_obj = sport_obj
        self.players = players
        self.slot_listings = slot_listings or SlotListings.from_players(players.values())
        self.solver: LineupSolver = solver or PulpHighsSolver()

    def get_optimal_lineup(self) -> list[SelectedPlayer] | None:
        positions = tuple(self.sport_obj.positions)
        slate = build_slate(self.sport_obj, self.players, self.slot_listings)
        slot_counts = Counter(positions)
        assignments = self.solver.solve(slate, slot_counts, self.sport_obj.salary_cap)

        if assignments is None:
            self.logger.warning(
                "optimizer: no feasible lineup for %s (%d slots, %d players)",
                self.sport_obj.name,
                len(positions),
                len(self.players),
            )
            return None

        # A solve that fills fewer than every slot is a misconfigured roster
        # (e.g. positions understating the true count), not a valid lineup.
        # Reject it loudly rather than write a short lineup to the sheet.
        if len(assignments) != len(positions):
            self.logger.error(
                "optimizer: %s filled %d of %d roster slots; discarding lineup",
                self.sport_obj.name,
                len(assignments),
                len(positions),
            )
            return None

        return [SelectedPlayer(self.players[a.person], a.slot, a.salary, a.points) for a in assignments]
