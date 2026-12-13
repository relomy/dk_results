import argparse
import datetime
import logging
import os
import pathlib
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from functools import partial
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from dfs_common import state
from dfs_common.discord import WebhookSender

from dk_results.config import load_and_apply_settings
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.logging import configure_logging
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.json_stable import to_stable_json
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope, production_sources_with_live_golf
from dk_results.services.snapshot_v3.ports import SnapshotDkPort, SnapshotSources
from dk_results.sheets.sheets_service import sheet_for_sport
from dk_results.sport_processor import (
    DkPort,
    NoLiveContestError,
    SportProcessor,
    SportProcessorConfig,
    StandingsUnavailableError,
    StandsParseError,
)
from dk_results.vip_lineups import load_vips

logger = logging.getLogger(__name__)

SportType = type[Sport]
SourcesOpener = Callable[[], AbstractContextManager[SnapshotSources]]


class FeedDkPort(DkPort, SnapshotDkPort, Protocol):
    """The DraftKings calls one live snapshot build makes: the processor's and the collector's."""


CONTEST_DIR = str(repo_file("contests"))
SALARY_DIR = str(repo_file("salary"))
COOKIES_FILE = str(repo_file("pickled_cookies_works.txt"))


def _build_bonus_sender() -> WebhookSender | None:
    notifications_enabled = os.getenv("DISCORD_NOTIFICATIONS_ENABLED", "true").strip().lower() not in {
        "0",
        "false",
        "no",
    }
    if not notifications_enabled:
        return None
    webhook = os.getenv("DISCORD_BONUS_WEBHOOK") or os.getenv("DISCORD_WEBHOOK")
    if not webhook:
        return None
    return WebhookSender(webhook)


def build_snapshot_payload(
    selected_contests: dict[str, int],
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    producer_commit: str | None = None,
    open_sources: SourcesOpener = production_sources_with_live_golf,
) -> dict[str, Any]:
    return build_snapshot_v3_envelope(
        dict(selected_contests),
        standings_limit=standings_limit,
        producer_commit=producer_commit,
        open_sources=open_sources,
    )


def write_snapshot_payload(path: pathlib.Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_stable_json(payload), encoding="utf-8")


def build_default_processor(
    *, write_optimal_lineup: bool = True, contest_db: ContestDatabase | None = None, dk: DkPort | None = None
) -> SportProcessor:
    """Construct the production SportProcessor with its real ports and config; ``dk`` replaces the real client."""
    return SportProcessor(
        contest_db=contest_db if contest_db is not None else ContestDatabase(str(state.contests_db_path())),
        dk=dk if dk is not None else DraftKings(),
        sheet_factory=sheet_for_sport,
        bonus_sender=_build_bonus_sender(),
        config=SportProcessorConfig(
            salary_dir=SALARY_DIR,
            contest_dir=CONTEST_DIR,
            cookies_file=COOKIES_FILE,
            write_optimal_lineup=write_optimal_lineup,
        ),
        now=datetime.datetime.now(ZoneInfo("America/New_York")),
        vips=load_vips(),
    )


def _log_contest_selection(selected: Mapping[str, int], idle: list[str], failed: list[str], *, requested: int) -> None:
    logger.info(
        "contest_selection selected=%s no_live=%d requested=%d",
        ",".join(selected) or "none",
        len(idle),
        requested,
    )
    if failed:
        logger.warning("contest_selection failed=%s", ",".join(failed))
    if idle:
        logger.debug("contest_selection idle=%s", ",".join(idle))


def _partition_live_contests(
    processor: SportProcessor,
    sport_names: list[str],
    choices: Mapping[str, SportType],
) -> tuple[dict[str, int], list[str], list[str]]:
    """Run each sport through the processor; return (selected, idle, failed) sports.

    Only a sport with no live contest is idle. A sport whose standings were
    unavailable/unparseable, or that raised an unexpected error (logged with
    its traceback and returned in ``failed``), is neither selected nor idle,
    so one bad sport degrades that sport only.
    """
    selected: dict[str, int] = {}
    idle: list[str] = []
    failed: list[str] = []
    for sport_name in sport_names:
        try:
            selected[sport_name] = processor.run(sport_name, choices[sport_name])
        except NoLiveContestError:
            idle.append(sport_name)
        except (StandingsUnavailableError, StandsParseError):
            continue
        except Exception:
            logger.exception("contest_selection sport=%s failed unexpectedly; skipping it", sport_name)
            failed.append(sport_name)
    return selected, idle, failed


def select_live_contests(
    processor: SportProcessor,
    sport_names: list[str],
    choices: Mapping[str, SportType],
) -> dict[str, int]:
    """Run each sport through the processor; the database decides which are live.

    A sport with no live contest (or unavailable/unparseable standings) is
    skipped (an unexpected error is logged and skipped too), so one bad sport
    degrades that sport only. Idle sports are the normal case, so they are
    reported in one summary line (and one DEBUG line naming them) rather than
    logged individually.
    """
    selected, idle, failed = _partition_live_contests(processor, sport_names, choices)
    _log_contest_selection(selected, idle, failed, requested=len(sport_names))
    return selected


def _recently_completed_contest_ids(
    contest_db: ContestDatabase,
    idle: list[str],
    choices: Mapping[str, SportType],
    now: datetime.datetime | None,
) -> dict[str, int]:
    """Map each idle sport to its primary contest completed inside the completion window."""
    now = now or datetime.datetime.now(datetime.UTC)
    filled: dict[str, int] = {}
    for sport_name in idle:
        sport_cls = choices[sport_name]
        row = contest_db.get_recently_completed_contest(
            sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=now
        )
        if row:
            filled[sport_name] = row[0]
    if filled:
        logger.info("contest_selection completed_in_window=%s", ",".join(filled))
    return filled


def build_live_snapshot(
    sport_names: list[str],
    *,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    producer_commit: str | None = None,
    processor: SportProcessor | None = None,
    contest_db: ContestDatabase | None = None,
    now: datetime.datetime | None = None,
    open_sources: SourcesOpener | None = None,
    dk: FeedDkPort | None = None,
) -> dict[str, Any] | None:
    """Select live contests via the DB-driven processor and build a multi-sport
    snapshot envelope. Returns ``None`` when no contest was selected.

    A sport with no live contest is filled from its primary ``COMPLETED``
    contest still inside the completion window (ADR-0015); a live contest in
    the same sport always wins. ``now`` (tz-aware) exists for testing. ``open_sources`` replaces the
    production sources the snapshot build reads through (the replay test).

    ``dk`` replaces only the DraftKings client, in both the default processor and the default
    sources, so the rest of the run is the production wiring (``--record-dk`` passes its recorder).

    This is the build step the snapshot feed reuses; it does not reimplement
    snapshot shaping (``build_snapshot_payload`` owns that).
    """
    choices = get_sport_choices()
    contest_db = contest_db or ContestDatabase(str(state.contests_db_path()))
    processor = processor if processor is not None else build_default_processor(contest_db=contest_db, dk=dk)
    open_sources = open_sources or partial(production_sources_with_live_golf, dk)
    selected, idle, failed = _partition_live_contests(processor, sport_names, choices)
    _log_contest_selection(selected, idle, failed, requested=len(sport_names))
    selected = {**selected, **_recently_completed_contest_ids(contest_db, idle, choices, now)}
    if not selected:
        return None
    return build_snapshot_payload(
        selected, standings_limit=standings_limit, producer_commit=producer_commit, open_sources=open_sources
    )


def main() -> None:
    """
    Use database and update Google Sheet with contest standings from DraftKings.
    """
    load_and_apply_settings()

    parser = argparse.ArgumentParser()
    choices: Mapping[str, SportType] = get_sport_choices()
    parser.add_argument(
        "-s",
        "--sport",
        choices=choices,
        required=True,
        help="Type of contest",
        nargs="+",
    )
    parser.add_argument(
        "--nolineups",
        dest="nolineups",
        action="store_false",
        help="If true, will not print VIP lineups",
    )
    parser.add_argument("-v", "--verbose", action="store_true", help="Increase verbosity")
    parser.add_argument(
        "--snapshot-out",
        help="Optional path to write a multi-sport snapshot envelope for selected contests.",
    )
    parser.add_argument(
        "--standings-limit",
        type=int,
        default=DEFAULT_STANDINGS_LIMIT,
        help="Standings row limit used for snapshot export output.",
    )
    args = parser.parse_args()
    configure_logging(level_override="DEBUG" if args.verbose else None)

    processor = build_default_processor(write_optimal_lineup=args.nolineups)
    selected_contests = select_live_contests(processor, args.sport, choices)

    if args.snapshot_out:
        if not selected_contests:
            logger.info("snapshot skipped: no contests selected; existing output preserved")
            return
        payload = build_snapshot_payload(
            selected_contests,
            standings_limit=args.standings_limit,
        )
        out_path = pathlib.Path(args.snapshot_out)
        write_snapshot_payload(out_path, payload)
        logger.info("snapshot selected_contests=%d", len(selected_contests))
        logger.info("snapshot output path=%s", out_path)


if __name__ == "__main__":
    main()
