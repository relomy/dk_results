"""Success markers: a file whose modification time says when a job last finished without failing.

A health check on another machine reads only that time.
"""

from __future__ import annotations

import logging

from dk_results.paths import repo_file

logger = logging.getLogger(__name__)

# In the ignored app log directory; log rotation names its files one by one, so it leaves these.
MARKER_DIR = repo_file("logs")


def mark_success(job: str) -> None:
    """Touch ``logs/<job>.last-success``. A failure is logged and never changes the run."""
    path = MARKER_DIR / f"{job}.last-success"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    except OSError:
        logger.warning("could not write the success marker %s", path, exc_info=True)
