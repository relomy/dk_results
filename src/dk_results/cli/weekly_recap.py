"""Post last week's recap of the group in ``recap_group.yaml`` to Discord (externally scheduled, weekly).

    uv run python weekly_recap.py [--dry-run] [--week-ending YYYY-MM-DD]

Reads the contest database and the saved standings, and asks DraftKings for nothing. Posts to
``DISCORD_RECAP_WEBHOOK`` only, once per week; the sole write is the record that a week was sent.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import os
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol

from dfs_common import state
from dfs_common.discord import WebhookSender, WebhookSendError

from dk_results import clock
from dk_results.config import load_and_apply_settings
from dk_results.contest_fetch import CONTEST_DIR
from dk_results.contest_replay import run_lock
from dk_results.logging import configure_logging
from dk_results.paths import repo_file
from dk_results.persistence.notification_store import NotificationStore
from dk_results.weekly_recap import GROUP_FILE, RecapWeek, build_recap, load_group, load_week, plain_text, render

logger = logging.getLogger(__name__)

WEBHOOK_SETTING = "DISCORD_RECAP_WEBHOOK"


class ComponentSender(Protocol):
    def send_components(self, components: list[dict]) -> None: ...


def _monday(text: str) -> RecapWeek:
    try:
        return RecapWeek(datetime.date.fromisoformat(text))
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="weekly_recap.py")
    parser.add_argument("--dry-run", action="store_true", help="Print the post and send nothing.")
    parser.add_argument(
        "--week-ending", type=_monday, metavar="DATE", help="The Monday an earlier week ended on (YYYY-MM-DD)."
    )
    return parser


def _arguments(argv: Sequence[str] | None, now: datetime.datetime) -> tuple[bool, RecapWeek]:
    """(dry run, week); exits with usage for a week that is not over."""
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    week = args.week_ending or RecapWeek.before(now)
    if not week.over_by(now):
        parser.error(f"the week ending {week.ending.isoformat()} is not over")
    return args.dry_run, week


def _webhook_sender(enabled: bool) -> ComponentSender | None:
    """The recap's own webhook, never ``DISCORD_WEBHOOK``; None (logged) when there is nowhere to send."""
    if not enabled:
        logger.info("weekly_recap not sent: DISCORD_NOTIFICATIONS_ENABLED is off")
        return None
    webhook = os.getenv(WEBHOOK_SETTING)
    if not webhook:
        logger.warning("weekly_recap not sent: %s is not set", WEBHOOK_SETTING)
        return None
    return WebhookSender(webhook)


def _post_once(
    db_path: Path, week: RecapWeek, components: list[dict[str, Any]], sender: ComponentSender, now: datetime.datetime
) -> int:
    ending = week.ending.isoformat()
    with run_lock(db_path.parent / "weekly_recap") as held:
        if not held:
            logger.info("weekly_recap skipped: another run holds the lock")
            return 0
        with closing(sqlite3.connect(db_path)) as conn:
            store = NotificationStore(conn)
            if store.has_weekly_recap(ending):
                logger.info("weekly_recap week_ending=%s already sent", ending)
                return 0
            try:
                sender.send_components(components)
            except WebhookSendError:
                # The error can carry the webhook URL, which is a secret.
                logger.error("weekly_recap week_ending=%s send failed; run it again to retry", ending)  # noqa: TRY400
                return 1
            store.record_weekly_recap(ending, now)
    logger.info("weekly_recap week_ending=%s sent", ending)
    return 0


def _components(
    db_path: Path, contest_dir: Path, week: RecapWeek, group: Mapping[str, str]
) -> list[dict[str, Any]] | None:
    """The week's message, or None (logged) when the group had no entries."""
    recap = build_recap(load_week(db_path, contest_dir, week, group))
    if recap is None:
        logger.info("weekly_recap week_ending=%s not sent: the group had no entries", week.ending.isoformat())
        return None
    return render(recap, week)


def main(
    argv: Sequence[str] | None = None,
    *,
    sender: ComponentSender | None = None,
    now: datetime.datetime | None = None,
    group_path: Path | None = None,
    db_path: Path | None = None,
    contest_dir: Path = Path(CONTEST_DIR),
) -> int:
    """Run once; 1 when the recap could not be built or sent.

    The keyword arguments replace Discord, the clock and the files read (tests).
    """
    settings = load_and_apply_settings()
    configure_logging()
    now = now or clock.now(datetime.UTC)
    dry_run, week = _arguments(argv, now)
    try:
        group = load_group(group_path or repo_file(GROUP_FILE))
        if not group:
            return 0
        db_path = db_path or Path(state.contests_db_path())
        components = _components(db_path, contest_dir, week, group)
        if components is None:
            return 0
        if dry_run:
            print(plain_text(components))
            return 0
        sender = sender or _webhook_sender(settings.discord_notifications_enabled)
        return _post_once(db_path, week, components, sender, now) if sender else 0
    except Exception:
        logger.exception("weekly_recap run failed")
        return 1
