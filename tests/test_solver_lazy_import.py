"""The solver stack (pulp, numpy) must not load until a lineup solve needs it."""

import subprocess
import sys


def test_importing_feed_cli_does_not_load_solver():
    code = (
        "import sys, dk_results.cli.snapshot_feed, dk_results.sport_processor;"
        "print('pulp' in sys.modules, 'numpy' in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.split() == ["False", "False"]
