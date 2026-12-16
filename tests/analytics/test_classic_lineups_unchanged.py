"""Characterization: classic sports optimize to the lineups ``main`` produced before the Showdown slate (#64).

The goldens in ``golden/classic_lineups_main.json`` were captured by running the
pre-#64 ``Optimizer`` (origin/main 5cd789d) over recorded NFL and NBA salary and
standings files. ``nba_all_points_tied`` scores every player 0, so every lineup
ties on points and the slot assignment is decided by the solver alone.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import pytest

from dk_results.analytics.optimizer import Optimizer
from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBASport, NFLSport

_RECORDED = Path(__file__).parents[1] / "feed" / "recorded_run"
_GOLDEN = json.loads((Path(__file__).parent / "golden" / "classic_lineups_main.json").read_text())
_SPORTS = {"NFL": NFLSport, "NBA": NBASport}


def _rows(name: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO((_RECORDED / name).read_text(encoding="utf-8-sig"))))


@pytest.mark.parametrize("case", ["nfl", "nba", "nba_all_points_tied"])
def test_classic_lineup_matches_main(case: str) -> None:
    golden = _GOLDEN[case]
    sport = _SPORTS[golden["sport"]]
    standings = parse_contest_standings(sport, _rows(golden["salary"]), _rows(golden["standings"]), 100)

    lineup = Optimizer(sport, standings.players, slot_listings=standings.slot_listings).get_optimal_lineup()

    assert lineup is not None
    assert sorted([s.slot, s.player.name, s.salary, s.points] for s in lineup) == golden["lineup"]


def test_recorded_pool_is_keyed_by_player_name() -> None:
    """``build_slate`` looks listings up by ``player.name`` while keying candidates by the pool key."""
    standings = parse_contest_standings(NFLSport, _rows("salary_0015.csv"), _rows("standings_0011.csv"), 100)

    assert standings.players
    assert all(key == player.name for key, player in standings.players.items())
