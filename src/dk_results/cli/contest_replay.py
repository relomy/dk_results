"""Publish a replay file for each completed contest that has none (externally scheduled).

    uv run python contest_replay.py [--dry-run]
    uv run python contest_replay.py --rebuild-list [--dry-run]

Reads the stored snapshots and ``results/recent.json``, and writes ``results/replay/<contest_id>.json``.
It also keeps ``results/replays.json``, the list of replays; ``--rebuild-list`` only builds that list again
from the stored replay files. Separate from the snapshot feed: nothing here changes what the feed publishes.
In ``DFS_STATE_DIR``, shared with ``live_replay.py``, it uses the list's lock and keeps the items still to be listed.
R2 credentials and the bucket name come from the environment, as for ``snapshot_feed.py``.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from dfs_common import state

from dk_results import clock
from dk_results.config import load_and_apply_settings
from dk_results.contest_replay import (
    LOCK_NAME,
    MAX_ATTEMPTS_PER_RUN,
    MAX_CONTESTS_PER_RUN,
    ContestRecord,
    ReplayStore,
    Report,
    publish_replays,
    rebuild_list,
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
    parser.add_argument("--rebuild-list", action="store_true", help="Only rebuild the list of replays.")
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
        "failed=%d failed_ids=%s unread_samples=%d start_expired=%d too_short=%d bytes=%d seconds=%.1f list_failed=%s",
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
        report.list_failed,
    )


def _exit_code(report: Report) -> int:
    return 1 if report.failed or report.unread_samples or report.list_failed else 0


def _list_lock(directory: Path | None, dry_run: bool) -> Path | None:
    """The lock on the list of replays; None without a state directory, and for a dry run, which writes nothing."""
    if dry_run:
        return None
    try:
        return (directory or state.require_state_dir()) / LOCK_NAME
    except Exception:
        logger.exception("contest_replay has no state directory, so it cannot update the list of replays")
        return None


def _note_missing_lock(report: Report, lock: Path | None, dry_run: bool) -> None:
    """A real run with no lock left the list of replays alone, which counts as failing to update it."""
    if lock is None and not dry_run:
        report.list_failed = True


def _rebuild(store: ReplayStore, lock: Path | None, now: datetime.datetime, dry_run: bool) -> int:
    """Rebuild the list; 1 when a stored file was left out or nothing could be written."""
    if lock is None and not dry_run:
        return 1
    try:
        listed, stored = rebuild_list(store, lock, now)
    except Exception:
        logger.exception("contest_replay rebuild failed; the list is unchanged")
        return 1
    logger.info(
        "contest_replay rebuild done dry_run=%s listed=%d bad=%d bad_keys=%s",
        lock is None,
        listed,
        len(stored.bad),
        ",".join(stored.bad) or "-",
    )
    return 1 if stored.bad else 0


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
    directory: Path | None = None,
) -> int:
    """Run once; 1 when a contest or the list failed, a sampled snapshot could not be read or the run could not
    start.

    ``store``, ``record_of``, ``now`` and ``directory`` replace R2, the contest database, the clock and the state
    directory (tests).
    """
    load_and_apply_settings()
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    configure_logging(level_override="DEBUG" if args.verbose else None)

    started = time.monotonic()
    limit, max_attempts = _limits(args)
    try:
        lock = _list_lock(directory, args.dry_run)
        bucket = store or R2ObjectStore.from_env()
        current = now or clock.now(datetime.UTC)
        if args.rebuild_list:
            return _rebuild(bucket, lock, current, args.dry_run)
        report = publish_replays(
            bucket,
            record_of or contest_records(),
            current,
            list_lock=lock,
            dry_run=args.dry_run,
            limit=limit,
            max_attempts=max_attempts,
        )
    except Exception:
        logger.exception("contest_replay run failed; nothing more is published")
        return 1
    _note_missing_lock(report, lock, args.dry_run)
    _log_report(report, time.monotonic() - started, args.dry_run)
    return _exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())
