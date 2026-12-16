"""Re-capture ``classic_lineups_main.json`` from the Optimizer of the checkout it runs in.

Run it from a checkout of the commit to pin (the goldens use origin/main 5cd789d, before #64)::

    git worktree add /tmp/dk-main 5cd789d
    cd /tmp/dk-main && uv sync --locked --all-groups
    uv run --locked python /path/to/tests/analytics/golden/capture_classic_goldens.py > classic_lineups_main.json

The recorded fixtures are read from the checkout's own ``tests/feed/recorded_run``.
"""

import csv
import io
import json
from pathlib import Path

from dk_results.analytics.optimizer import Optimizer
from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBASport, NFLSport

RECORDED = Path("tests/feed/recorded_run")
CASES = {
    "nfl": ("salary_0015.csv", "standings_0011.csv", NFLSport),
    "nba": ("salary_0014.csv", "standings_0013.csv", NBASport),
    "nba_all_points_tied": ("salary_0014.csv", "standings_0011.csv", NBASport),
}


def _rows(name: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO((RECORDED / name).read_text(encoding="utf-8-sig"))))


def main() -> None:
    out: dict[str, object] = {
        "_source": "Captured by the Optimizer of origin/main 5cd789d over tests/feed/recorded_run"
    }
    for case, (salary, standings, sport) in CASES.items():
        pool = parse_contest_standings(sport, _rows(salary), _rows(standings), 100).players
        lineup = Optimizer(sport, pool).get_optimal_lineup()
        assert lineup is not None
        out[case] = {
            "salary": salary,
            "standings": standings,
            "sport": sport.name,
            "objective": round(sum(s.player.fpts for s in lineup), 2),
        }
    print(json.dumps(out, indent=1))


main()
