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
import datetime
import logging
import os
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from dfs_common import state
from dfs_common.discord import WebhookSender

from dk_results import clock
from dk_results.config import load_and_apply_settings
from dk_results.contest_fetch import ContestFetchPort
from dk_results.domain.sport import get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.draftkings.cookies import CookieStore
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.feed.object_store import ObjectStore
from dk_results.feed.pipeline import run_feed
from dk_results.feed.producer_commit import resolve_producer_commit
from dk_results.feed.published import SnapshotReader, read_last_published
from dk_results.feed.r2 import R2ObjectStore
from dk_results.feed.recent_results import update_recent_results
from dk_results.feed.record_run import record_feed_run
from dk_results.logging import configure_logging
from dk_results.notifications.stale_cookie_alert import alert_if_cookies_stale
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.ports import SnapshotDkPort
from dk_results.stat_lines import StatLines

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


def _build_snapshot(
    args: argparse.Namespace,
    sport_names: list[str],
    producer_commit: str | None,
    dk: SnapshotDkPort | None,
    now: datetime.datetime,
    last_published: SnapshotReader,
    extras_enabled: bool,
) -> dict[str, Any] | None:
    """The feed's build; with ``--record-dk``, the same build with its DraftKings calls recorded."""
    if args.record_dk:
        return record_feed_run(
            sport_names,
            out_dir=args.record_dk,
            standings_limit=args.standings_limit,
            producer_commit=producer_commit,
            inner=dk,
            now=now,
            last_published=last_published,
            extras_enabled=extras_enabled,
        )
    return build_live_snapshot(
        sport_names,
        standings_limit=args.standings_limit,
        producer_commit=producer_commit,
        dk=dk,
        now=now,
        last_published=last_published,
        stat_lines=StatLines.from_state_dir(extras_enabled=extras_enabled),
    )


def _alert_if_cookies_stale(notifications_enabled: bool, now: datetime.datetime) -> None:
    """Best-effort missing/stale-cookie alert; never fails the feed.

    With notifications off it does nothing at all, not even open the contests DB (whose schema init writes).
    """
    if not notifications_enabled:
        return
    webhook = os.getenv("DISCORD_WEBHOOK")
    try:
        schema_db = ContestDatabase(str(state.contests_db_path()))
        try:
            schema_db.ensure_schema()
            alert_if_cookies_stale(
                NotificationStore(schema_db.conn),
                WebhookSender(webhook) if webhook else None,
                notifications_enabled=notifications_enabled,
                cookies=CookieStore(),
                now=now,
            )
        finally:
            schema_db.close()
    except Exception:
        logger.exception("stale-cookie alert failed")


def _publish_recent_results(
    store: ObjectStore | None,
    dk: ContestFetchPort | None,
    contest_db: ContestDatabase | None,
    sport_names: list[str],
    now: datetime.datetime,
) -> None:
    """Best-effort update of ``results/recent.json`` after the upload step; never fails the feed.

    ``store`` is None on a run with nothing to publish, which has not opened one yet; a dependency that is
    still None is built here, inside the guard, so one that cannot be built fails the update, not the run.
    A ``contest_db`` passed in stays open for its owner.
    """
    try:
        results_store = store if store is not None else R2ObjectStore.from_env()
        results_dk = dk if dk is not None else DraftKings()
        results_db = contest_db if contest_db is not None else ContestDatabase(str(state.contests_db_path()))
        try:
            update_recent_results(results_store, results_dk, results_db, get_sport_choices(), sport_names, now)
        finally:
            if contest_db is None:
                results_db.close()
    except Exception:
        logger.exception("recent results update failed")


def _upload(snapshot: dict[str, Any], store: ObjectStore | None) -> ObjectStore:
    """Load ``snapshot`` into ``store``, or into R2 when none is given; the store it went to."""
    target = store if store is not None else R2ObjectStore.from_env()
    run_feed(snapshot, target)
    return target


def _published_reader(store: ObjectStore | None) -> SnapshotReader:
    """Reads the last snapshot from ``store``, or from R2 when none is given, only when the build asks."""
    return lambda: read_last_published(store if store is not None else R2ObjectStore.from_env())


def _run_time(now: datetime.datetime | None) -> datetime.datetime:
    """The run's time: the one a test injects, else the clock, read once at the start of the run."""
    return now or clock.now(datetime.UTC)


def main(
    argv: Sequence[str] | None = None,
    *,
    dk: SnapshotDkPort | None = None,
    now: datetime.datetime | None = None,
    store: ObjectStore | None = None,
    contest_db: ContestDatabase | None = None,
) -> int:
    """Build, publish and load one snapshot, then update ``results/recent.json``.

    ``dk`` replaces the DraftKings client, ``now`` the clock, ``store`` the object store and ``contest_db`` the
    contest database the results read (tests).
    """
    settings = load_and_apply_settings()

    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    configure_logging(level_override="DEBUG" if args.verbose else None)

    now = _run_time(now)
    _alert_if_cookies_stale(settings.discord_notifications_enabled, now)

    sport_names = list(args.sport) if args.sport else list(get_sport_choices())

    producer_commit = resolve_producer_commit(os.environ, _run_git)
    snapshot = _build_snapshot(
        args,
        sport_names,
        producer_commit,
        dk,
        now,
        _published_reader(store),
        settings.stat_line_extras_enabled,
    )
    if snapshot is None:
        logger.info("feed skipped: nothing to publish; latest pointer left intact")
    else:
        store = _upload(snapshot, store)
    _publish_recent_results(store, dk, contest_db, sport_names, now)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
