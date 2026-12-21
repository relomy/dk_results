"""The solver stack (pulp, numpy) must not load until a lineup solve needs it."""

import os
import subprocess
import sys


def test_importing_feed_cli_does_not_load_solver():
    code = (
        "import sys, dk_results.cli.snapshot_feed, dk_results.sport_processor;"
        "print('pulp' in sys.modules, 'numpy' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", "False"]


_IDLE_TICK = """
import datetime, sys, tempfile
from contextlib import contextmanager
from pathlib import Path
from dk_results.feed import live_selection
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.snapshot_v3.ports import SnapshotSources

now = datetime.datetime(2026, 10, 10, 12, 0, tzinfo=datetime.UTC)
db = ContestDatabase(":memory:")
db.ensure_schema()
salary_dir = Path(sys.argv[1])

@contextmanager
def open_sources():
    yield SnapshotSources(dk=None, contest_db=db, now=now, salary_dir=salary_dir, vips=())

snapshot = live_selection.build_live_snapshot(
    ["NFL", "NBA"], processor=object(), contest_db=db, now=now, open_sources=open_sources
)
print(snapshot is None, "pulp" in sys.modules, "numpy" in sys.modules)
"""


def test_an_idle_tick_does_not_load_the_solver(tmp_path):
    env = {**os.environ, "DFS_STATE_DIR": str(tmp_path / "state")}
    out = subprocess.run(
        [sys.executable, "-I", "-c", _IDLE_TICK, str(tmp_path)], capture_output=True, text=True, check=True, env=env
    )
    assert out.stdout.split() == ["True", "False", "False"]
