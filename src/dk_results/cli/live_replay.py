"""Publish a replay file for each running contest (externally scheduled, just after each snapshot).

    uv run python live_replay.py [--dry-run]

Reads the day manifest and the new snapshots, and writes ``results/live-replay/<contest_id>.json``. Separate from
the snapshot feed: nothing here changes what the feed publishes. Keeps its state in ``<DFS_STATE_DIR>/live_replay``
and lets only one run at a time use it. A contest published as over also goes into ``results/replays.json``. R2
credentials and the bucket name come from the environment, as for ``snapshot_feed.py``.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import time
from collections.abc import Sequence
from pathlib import Path

from dfs_common import state

from dk_results import clock
from dk_results.config import load_and_apply_settings
from dk_results.contest_replay import LiveReport, ReplayStore, publish_live_replays
from dk_results.feed.r2 import R2ObjectStore
from dk_results.logging import configure_logging

logger = logging.getLogger(__name__)

STATE_DIRNAME = "live_replay"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="live_replay.py")
    parser.add_argument("--dry-run", action="store_true", help="Build and report, publishing and saving nothing.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Increase verbosity")
    return parser


def _log_report(report: LiveReport, seconds: float, dry_run: bool) -> None:
    if report.locked:
        logger.info("live_replay skipped: another run holds the lock")
        return
    logger.info(
        "live_replay done dry_run=%s read=%d published=%d published_ids=%s backfilling=%s failed=%d seconds=%.1f "
        "list_failed=%s",
        dry_run,
        report.read,
        len(report.published),
        ",".join(report.published) or "-",
        ",".join(report.backfilling) or "-",
        len(report.failed),
        seconds,
        report.list_failed,
    )


def _exit_code(report: LiveReport) -> int:
    return 1 if report.failed or report.list_failed else 0


def main(
    argv: Sequence[str] | None = None,
    *,
    store: ReplayStore | None = None,
    directory: Path | None = None,
    now: datetime.datetime | None = None,
) -> int:
    """Run once; 1 when a snapshot or an upload failed or the run could not start.

    ``store``, ``directory`` and ``now`` replace R2, the state directory and the clock (tests).
    """
    load_and_apply_settings()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    configure_logging(level_override="DEBUG" if args.verbose else None)

    started = time.monotonic()
    try:
        report = publish_live_replays(
            store or R2ObjectStore.from_env(),
            directory or state.require_state_dir() / STATE_DIRNAME,
            now or clock.now(datetime.UTC),
            dry_run=args.dry_run,
        )
    except Exception:
        logger.exception("live_replay run failed")
        return 1
    _log_report(report, time.monotonic() - started, args.dry_run)
    return _exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
