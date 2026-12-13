"""Snapshot feed entry point (externally scheduled).

One command that builds, publishes, and loads a multi-sport snapshot into the
dashboard's object store. Runs on the existing scheduler; keeps no local state.

    uv run python snapshot_feed.py

Sports default to every supported sport; the database decides which have live
contests. R2 credentials come from the environment
(``R2_ACCOUNT_ID``, ``R2_ACCESS_KEY_ID``, ``R2_SECRET_ACCESS_KEY``) and the
bucket name from ``R2_BUCKET``.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path

from dfs_common import state

from dk_results.cli.db_main import build_default_processor, build_live_snapshot
from dk_results.config import load_and_apply_settings
from dk_results.domain.sport import get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.feed.pipeline import run_feed
from dk_results.feed.producer_commit import resolve_producer_commit
from dk_results.feed.r2 import R2ObjectStore
from dk_results.feed.record_run import record_live_snapshot
from dk_results.logging import configure_logging
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.snapshot_v3.collector import production_sources
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.live_golf import production_live_golf

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="snapshot_feed.py")
    choices = get_sport_choices()
    parser.add_argument(
        "-s",
        "--sport",
        choices=choices,
        nargs="+",
        help="Sports to cover. Defaults to every supported sport.",
    )
    parser.add_argument(
        "--standings-limit",
        type=int,
        default=DEFAULT_STANDINGS_LIMIT,
        help="Standings row limit for the snapshot envelope.",
    )
    parser.add_argument(
        "--record-dk",
        type=Path,
        metavar="DIR",
        help="Also record this run's DraftKings calls, clock, VIPs, contest rows and payload into DIR. "
        "The run itself is unchanged: it uploads and writes sheets as normal.",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Increase verbosity")
    return parser


def _run_git(args: list[str]) -> str:
    """Run git in the producer's own checkout, whatever the working directory."""
    result = subprocess.run(
        ["git", *args],
        cwd=repo_file(),
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    return result.stdout


def _record_snapshot(args: argparse.Namespace, sport_names: list[str], producer_commit: str | None):
    """The feed's build, as it runs in production, with its DraftKings calls recorded into ``--record-dk``."""
    contest_db = ContestDatabase(str(state.contests_db_path()))
    return record_live_snapshot(
        sport_names,
        out_dir=args.record_dk,
        standings_limit=args.standings_limit,
        producer_commit=producer_commit,
        contest_db=contest_db,
        dk=DraftKings(),
        make_processor=lambda dk: build_default_processor(contest_db=contest_db, dk=dk),
        open_sources=lambda dk: production_sources(dk=dk, live_golf=production_live_golf()),
    )


def _build_snapshot(args: argparse.Namespace, sport_names: list[str], producer_commit: str | None):
    if args.record_dk:
        return _record_snapshot(args, sport_names, producer_commit)
    return build_live_snapshot(sport_names, standings_limit=args.standings_limit, producer_commit=producer_commit)


def main(argv: Sequence[str] | None = None) -> int:
    load_and_apply_settings()

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    configure_logging(level_override="DEBUG" if args.verbose else None)

    sport_names = list(args.sport) if args.sport else list(get_sport_choices())

    producer_commit = resolve_producer_commit(os.environ, _run_git)
    snapshot = _build_snapshot(args, sport_names, producer_commit)
    if snapshot is None:
        logger.info("feed skipped: no live contests selected; latest pointer left intact")
        return 0

    store = R2ObjectStore.from_env()
    result = run_feed(snapshot, store)
    logger.info("feed complete uploaded keys=%s", ",".join(result.uploaded_keys))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
