"""Post the GIF of each contest's final replay to Discord (externally scheduled).

    uv run python replay_gif.py [--dry-run [--contest-id ID]]

Does nothing unless ``REPLAY_GIF_ENABLED`` is set. Reads the results messages sent from the contest database and the
live replay files from R2, draws each GIF with the command in ``REPLAY_GIF_DIR`` and posts it as its own message,
once. Keeps its state in ``<DFS_STATE_DIR>/replay_gif`` and lets only one run at a time use it. A failure here
changes nothing for the other jobs.
"""

from __future__ import annotations

import argparse
import datetime
import logging
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

from dfs_common import state

from dk_results import clock, discord_announcements
from dk_results.bot.discord_rest import DiscordRest
from dk_results.config import RuntimeSettings, load_runtime_settings
from dk_results.contest_replay import run_lock
from dk_results.domain.sport import get_sport
from dk_results.feed.object_store import ObjectStore
from dk_results.feed.r2 import R2ObjectStore
from dk_results.logging import configure_logging
from dk_results.persistence.notification_store import NotificationStore
from dk_results.replay_gif import FileSender, GifReport, Renderer, forget, preview_gif, publish_replay_gifs

logger = logging.getLogger(__name__)

STATE_DIRNAME = "replay_gif"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="replay_gif.py")
    parser.add_argument("--dry-run", action="store_true", help="Make the GIFs and report, posting and saving nothing.")
    parser.add_argument("--contest-id", help="With --dry-run: this contest, however old.")
    parser.add_argument("-v", "--verbose", action="store_true", help="Increase verbosity")
    return parser


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.contest_id and not args.dry_run:
        parser.error("--contest-id needs --dry-run")
    configure_logging(level_override="DEBUG" if args.verbose else None)
    return args


def _log_report(report: GifReport, dry_run: bool) -> None:
    if not (report.posted or report.skipped or report.failed):
        return
    logger.info(
        "replay_gif done dry_run=%s posted=%s skipped=%s failed=%s waiting=%s",
        dry_run,
        ",".join(report.posted) or "-",
        ",".join(report.skipped) or "-",
        ",".join(report.failed) or "-",
        ",".join(report.waiting) or "-",
    )


def _run(
    args: argparse.Namespace,
    settings: RuntimeSettings,
    directory: Path,
    store: ObjectStore | None,
    sender: FileSender | None,
    now: datetime.datetime | None,
) -> int:
    """The run, with the job's lock held."""
    assert settings.replay_gif_dir is not None
    store = store or R2ObjectStore.from_env()
    now = now or clock.now(datetime.UTC)
    renderer = Renderer(Path(settings.replay_gif_dir).expanduser(), settings.replay_gif_node)

    def message(replay: Mapping[str, Any]) -> str:
        # The replay has the feed's lower-case sport key; announcements use the sport's name.
        sport = get_sport(replay["sport"])
        return discord_announcements.build_replay_gif_announcement(
            sport_name=sport.name if sport else replay["sport"].upper(),
            contest_name=replay["contest_name"],
            dk_id=int(replay["contest_id"]),
            dashboard_base_url=settings.dashboard_base_url,
        )

    if missing := renderer.missing():
        logger.error("replay_gif cannot run: %s", missing)
        return 1
    if args.contest_id:
        try:
            preview = preview_gif(store, renderer, message, args.contest_id)
        except LookupError as error:
            logger.error("replay_gif dry run: %s", error)  # noqa: TRY400 (an expected answer, no traceback)
            return 1
        if isinstance(preview, str):
            logger.info("replay_gif dry run would skip contest_id=%s; %s", args.contest_id, preview)
        else:
            text, gif = preview
            logger.info(
                "replay_gif dry run would post contest_id=%s bytes=%d message=%r", args.contest_id, len(gif), text
            )
        return 0
    with closing(sqlite3.connect(state.contests_db_path())) as conn:
        report = publish_replay_gifs(
            store=store,
            notifications=NotificationStore(conn),
            renderer=renderer,
            sender=sender,
            message=message,
            directory=directory,
            now=now,
        )
    _log_report(report, args.dry_run)
    return 1 if report.failed else 0


def _switch_off(settings: RuntimeSettings) -> None:
    """Drop the job's state, so that switching on again posts nothing already announced."""
    logger.debug("replay_gif is off")
    if not settings.dfs_state_dir:
        return
    directory = state.require_state_dir() / STATE_DIRNAME
    if not directory.is_dir():
        return
    # Under the lock, or a run in progress would save the state back. With it held, the next run does this.
    with run_lock(directory) as held:
        if held:
            forget(directory)


def _cannot_run(settings: RuntimeSettings, args: argparse.Namespace, sender: FileSender | None) -> str | None:
    """The setting a run needs and lacks, or ``None``."""
    if not settings.replay_gif_dir:
        return "REPLAY_GIF_DIR is not set"
    if args.dry_run or sender is not None:
        return None
    if not settings.bot_token or settings.discord_channel_id is None:
        return "DISCORD_BOT_TOKEN or DISCORD_CHANNEL_ID not set"
    return None


def _sender(settings: RuntimeSettings, args: argparse.Namespace, sender: FileSender | None) -> FileSender | None:
    """Where to post: ``None`` in a dry run."""
    if args.dry_run:
        return None
    if sender is not None:
        return sender
    assert settings.bot_token is not None
    assert settings.discord_channel_id is not None
    return DiscordRest(settings.bot_token, settings.discord_channel_id)


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: RuntimeSettings | None = None,
    store: ObjectStore | None = None,
    sender: FileSender | None = None,
    now: datetime.datetime | None = None,
) -> int:
    """Run once; 1 when a GIF failed or the run could not start.

    The keyword arguments replace the loaded settings, R2, Discord and the clock (tests).
    """
    settings = settings or load_runtime_settings()
    args = _arguments(argv)
    try:
        if not (args.dry_run or (settings.replay_gif_enabled and settings.discord_notifications_enabled)):
            _switch_off(settings)
            return 0
        if missing := _cannot_run(settings, args, sender):
            logger.error("replay_gif cannot run: %s", missing)
            return 1
        directory = state.require_state_dir() / STATE_DIRNAME
        with run_lock(directory) as held:
            if held:
                return _run(args, settings, directory, store, _sender(settings, args, sender), now)
            logger.info("replay_gif skipped: another run holds the lock")
            return 0
    except Exception:
        logger.exception("replay_gif run failed")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
