"""Publish a replay file for each completed contest that has none (externally scheduled).

    uv run python contest_replay.py [--dry-run]

Reads the stored snapshots and ``results/recent.json``, and writes ``results/replay/<contest_id>.json``.
Separate from the snapshot feed: nothing here changes what the feed publishes. Keeps no local state.
R2 credentials and the bucket name come from the environment, as for ``snapshot_feed.py``.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import time
from collections.abc import Callable, Sequence

from dfs_common import state

from dk_results import clock
from dk_results.config import load_and_apply_settings
from dk_results.contest_replay import (
    MAX_ATTEMPTS_PER_RUN,
    MAX_CONTESTS_PER_RUN,
    ContestRecord,
    ReplayStore,
    Report,
    publish_replays,
)
from dk_results.feed.r2 import R2ObjectStore
from dk_results.logging import configure_logging
from dk_results.persistence.contestdatabase import ContestDatabase

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="contest_replay.py")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Build and report, publishing nothing. Covers every missing replay unless --limit is given.",
    )
    parser.add_argument("--limit", type=int, help=f"Replays to build this run (default: {MAX_CONTESTS_PER_RUN}).")
    parser.add_argument("-v", "--verbose", action="store_true", help="Increase verbosity")
    return parser


def contest_records() -> Callable[[str], ContestRecord]:
    """Records by contest id from the contest database; empty ones where there is no database."""
    try:
        path = state.contests_db_path()
        if not path.is_file():
            raise FileNotFoundError(path)
        database = ContestDatabase(str(path))
    except Exception:
        logger.warning("contest_replay has no contest database; using the snapshots alone", exc_info=True)
        return lambda _contest_id: ContestRecord()

    def lookup(contest_id: str) -> ContestRecord:
        row = database.get_contest_by_id(int(contest_id))
        if row is None:
            return ContestRecord()
        cancelled = str(row.contest_state or "").strip().lower() in {"cancelled", "canceled"}
        return ContestRecord(row.completed_at, cancelled)

    return lookup


def _log_report(report: Report, seconds: float, dry_run: bool) -> None:
    for built in report.built:
        logger.info(
            "contest_replay contest_id=%s sport=%s ends_final=%s steps=%d snapshots=%d bytes=%d "
            "unfinished_pct=%s start_delay_min=%d last_step_at=%s completed_at=%s",
            built.contest_id,
            built.sport,
            built.ends_final,
            built.steps,
            built.snapshots,
            built.size_bytes,
            built.unfinished_pct,
            built.start_delay_min,
            built.last_step_at,
            built.completed_at,
        )
    logger.info(
        "contest_replay done dry_run=%s found=%d already_published=%d waiting=%d built=%d not_final=%d "
        "failed=%d failed_ids=%s unread_samples=%d start_expired=%d too_short=%d bytes=%d seconds=%.1f",
        dry_run,
        report.found,
        report.already_published,
        report.waiting,
        len(report.built),
        sum(not built.ends_final for built in report.built),
        len(report.failed),
        ",".join(report.failed) or "-",
        report.unread_samples,
        report.start_expired,
        report.too_short,
        sum(built.size_bytes for built in report.built),
        seconds,
    )


def _limits(args: argparse.Namespace) -> tuple[int | None, int | None]:
    """(replays to build, contests to try); a dry run without --limit covers them all."""
    if args.limit is None and args.dry_run:
        return None, None
    limit = MAX_CONTESTS_PER_RUN if args.limit is None else args.limit
    return limit, max(limit, MAX_ATTEMPTS_PER_RUN)


def main(
    argv: Sequence[str] | None = None,
    *,
    store: ReplayStore | None = None,
    record_of: Callable[[str], ContestRecord] | None = None,
    now: datetime.datetime | None = None,
) -> int:
    """Run once; 1 when a contest failed, a sampled snapshot could not be read or the run could not start.

    ``store``, ``record_of`` and ``now`` replace R2, the contest database and the clock (tests).
    """
    load_and_apply_settings()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    configure_logging(level_override="DEBUG" if args.verbose else None)

    started = time.monotonic()
    limit, max_attempts = _limits(args)
    try:
        report = publish_replays(
            store or R2ObjectStore.from_env(),
            record_of or contest_records(),
            now or clock.now(datetime.UTC),
            dry_run=args.dry_run,
            limit=limit,
            max_attempts=max_attempts,
        )
    except Exception:
        logger.exception("contest_replay run failed; nothing more is published")
        return 1
    _log_report(report, time.monotonic() - started, args.dry_run)
    return 1 if report.failed or report.unread_samples else 0


if __name__ == "__main__":
    raise SystemExit(main())
