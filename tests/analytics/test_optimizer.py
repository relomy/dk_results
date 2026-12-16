"""Tests for the ``Optimizer`` orchestrator over a ``LineupSolver``."""

from collections.abc import Mapping

from dk_results.analytics.lineup_solver import Candidate
from dk_results.analytics.optimizer import Optimizer, SelectedPlayer
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import Sport


class _TinySport(Sport):
    name = "TINYTEST"
    positions = ("QB", "RB", "FLEX", "DST")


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


class _RecordingSolver:
    def __init__(self, assignments: list[Candidate] | None) -> None:
        self.assignments = assignments
        self.calls: list[tuple[list[Candidate], Mapping[str, int], int]] = []

    def solve(self, candidates, slot_counts, salary_cap):
        self.calls.append((list(candidates), slot_counts, salary_cap))
        return self.assignments


def test_get_optimal_lineup_maps_assignments_to_selected_players() -> None:
    players = _slate()
    # A full roster: one assignment per slot in _TinySport.positions.
    solver = _RecordingSolver(
        [
            Candidate("QB1", "QB", 5000, 20.0),
            Candidate("RB1", "RB", 5000, 15.0),
            Candidate("RB2", "FLEX", 4000, 10.0),
            Candidate("49ers ", "DST", 3000, 5.0),
        ]
    )

    result = Optimizer(_TinySport, players, solver=solver).get_optimal_lineup()

    assert result == [
        SelectedPlayer(players["QB1"], "QB", 5000, 20.0),
        SelectedPlayer(players["RB1"], "RB", 5000, 15.0),
        SelectedPlayer(players["RB2"], "FLEX", 4000, 10.0),
        SelectedPlayer(players["49ers "], "DST", 3000, 5.0),
    ]


def test_salary_cap_read_from_sport() -> None:
    class _CappedSport(_TinySport):
        salary_cap = 12345

    solver = _RecordingSolver([])
    Optimizer(_CappedSport, _slate(), solver=solver).get_optimal_lineup()

    _, slot_counts, salary_cap = solver.calls[0]
    assert salary_cap == 12345
    assert dict(slot_counts) == {"QB": 1, "RB": 1, "FLEX": 1, "DST": 1}


def test_get_optimal_lineup_does_not_mutate_players_dict() -> None:
    players = _slate()
    before = dict(players)

    Optimizer(_TinySport, players).get_optimal_lineup()

    # No rename hack: the digit-leading key survives and nothing is added/removed.
    assert players == before
    assert "49ers " in players
    assert "FortyNiners " not in players


def test_get_optimal_lineup_does_not_mutate_player_pos() -> None:
    players = _slate()
    positions_before = {key: player.pos for key, player in players.items()}

    Optimizer(_TinySport, players).get_optimal_lineup()

    assert {key: player.pos for key, player in players.items()} == positions_before


def test_get_optimal_lineup_end_to_end_is_valid_and_optimal() -> None:
    players = _slate()

    result = Optimizer(_TinySport, players).get_optimal_lineup()

    assert result is not None
    assert sorted(sp.slot for sp in result) == sorted(_TinySport.positions)
    # Ties are solver-dependent; assert the objective, not a tie-broken roster.
    assert sum(sp.points for sp in result) == 50.0


class _ShowdownSport(Sport):
    name = "SHOWTEST"
    positions = ("CPT", "FLEX", "FLEX")


def _showdown_pool() -> tuple[dict[str, Player], SlotListings]:
    """Each person has a CPT listing at 1.5x the FLEX salary; the pool holds base points."""
    people = {"Ace": (6000, 20.0), "Bee": (4000, 12.0), "Cal": (2000, 6.0), "Dee": (2000, 3.0)}
    players: dict[str, Player] = {}
    listings = SlotListings()
    for name, (salary, fpts) in people.items():
        listings.add(_player(name, "CPT", salary * 3 // 2, 0.0))
        flex = _player(name, "FLEX", salary, fpts)
        listings.add(flex)
        players[name] = flex
    return players, listings


def test_showdown_end_to_end_prefers_best_captain_with_cpt_price_and_points() -> None:
    players, listings = _showdown_pool()
    cpt_sport = type("CapSport", (_ShowdownSport,), {"salary_cap": 14000})

    result = Optimizer(cpt_sport, players, slot_listings=listings).get_optimal_lineup()

    assert result is not None
    assert len({sp.player.name for sp in result}) == 3
    captain = next(sp for sp in result if sp.slot == "CPT")
    # Ace CPT (9000, 30 pts) + Bee (4000) + Cal (2000) = 15000 is over; Bee CPT
    # (6000, 18) + Ace (6000) + Cal (2000) = 14000 scores 44, the best affordable.
    assert captain.player.name == "Bee"
    assert (captain.salary, captain.points) == (6000, 18.0)
    assert sum(sp.salary for sp in result) <= 14000
    assert sum(sp.points for sp in result) == 44.0
