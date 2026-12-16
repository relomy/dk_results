"""Characterization: classic sports optimize to the objective ``main`` reached before the Showdown slate (#64).

``golden/classic_lineups_main.json`` holds the total points of the pre-#64
``Optimizer`` (origin/main 5cd789d) over recorded NFL and NBA salary and
standings files; ``golden/capture_classic_goldens.py`` re-captures it (see
docs/TESTING.md). Every case has tied optima, and ADR-0019 says tests do not
pin a tie-broken roster, so each asserts the objective and a valid roster.
``nba_all_points_tied`` scores every player 0, so every valid lineup ties.
"""

from __future__ import annotations

import csv
import io
import json
from collections import Counter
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
    assert round(sum(s.points for s in lineup), 2) == golden["objective"]
    assert sum(s.salary for s in lineup) <= sport.salary_cap
    assert Counter(s.slot for s in lineup) == Counter(sport.positions)
    assert len({s.player.name for s in lineup}) == len(lineup)


def test_recorded_pool_is_keyed_by_player_name() -> None:
    """``build_slate`` looks listings up by ``player.name`` while keying candidates by the pool key."""
    standings = parse_contest_standings(NFLSport, _rows("salary_0015.csv"), _rows("standings_0011.csv"), 100)

    assert standings.players
    assert all(key == player.name for key, player in standings.players.items())
