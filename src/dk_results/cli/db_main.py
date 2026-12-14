import argparse
import datetime
import logging
import pathlib
from collections.abc import Mapping
from typing import Any

from dfs_common import state

from dk_results import clock
from dk_results.config import load_and_apply_settings
from dk_results.contest_fetch import SALARY_DIR, fetch_with
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.feed.default_writer import build_default_processor
from dk_results.feed.live_selection import build_live_snapshot, select_live_contests
from dk_results.logging import configure_logging
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.json_stable import to_stable_json
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor
from dk_results.vip_lineups import load_vips

__all__ = ["build_live_snapshot", "main", "write_snapshot_payload"]

logger = logging.getLogger(__name__)

SportType = type[Sport]


def write_snapshot_payload(path: pathlib.Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(to_stable_json(payload), encoding="utf-8")


def _write_live_sports(
    sport_names: list[str],
    choices: Mapping[str, SportType],
    *,
    processor: SportProcessor,
    contest_db: ContestDatabase,
    vips: list[str],
    now: datetime.datetime,
) -> None:
    """Fetch each live sport once and write it to its sheet."""
    sources = SnapshotSources(
        dk=DraftKings(), contest_db=contest_db, now=now, salary_dir=pathlib.Path(SALARY_DIR), vips=tuple(vips)
    )
    for contest in select_live_contests(contest_db, sport_names, choices, fetch_with(sources), now).values():
        processor.write(contest)


def _write_snapshot(
    args: argparse.Namespace, *, processor: SportProcessor, contest_db: ContestDatabase, now: datetime.datetime
) -> None:
    """Fetch each sport once, write its sheet and the snapshot envelope at ``--snapshot-out``."""
    payload = build_live_snapshot(
        args.sport, standings_limit=args.standings_limit, processor=processor, contest_db=contest_db, now=now
    )
    if payload is None:
        logger.info("snapshot skipped: no contests selected; existing output preserved")
        return
    out_path = pathlib.Path(args.snapshot_out)
    write_snapshot_payload(out_path, payload)
    logger.info("snapshot selected_contests=%d", len(payload["sports"]))
    logger.info("snapshot output path=%s", out_path)


def _parse_args(choices: Mapping[str, SportType]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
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
    return parser.parse_args()


def main() -> None:
    """
    Use database and update Google Sheet with contest standings from DraftKings.
    """
    load_and_apply_settings()

    choices: Mapping[str, SportType] = get_sport_choices()
    args = _parse_args(choices)
    configure_logging(level_override="DEBUG" if args.verbose else None)

    contest_db = ContestDatabase(str(state.contests_db_path()))
    vips = load_vips()
    now = clock.now(datetime.UTC)
    processor = build_default_processor(now=now, write_optimal_lineup=args.nolineups, contest_db=contest_db, vips=vips)
    if args.snapshot_out:
        _write_snapshot(args, processor=processor, contest_db=contest_db, now=now)
    else:
        _write_live_sports(args.sport, choices, processor=processor, contest_db=contest_db, vips=vips, now=now)


if __name__ == "__main__":
    main()
