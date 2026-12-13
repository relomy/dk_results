import argparse
import datetime
import logging
import pathlib
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from typing import Any
from zoneinfo import ZoneInfo

from dfs_common import state

from dk_results.config import load_and_apply_settings
from dk_results.contest_fetch import SALARY_DIR, FetchedContest, fetch_contest
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.feed.default_writer import build_default_processor
from dk_results.feed.live_selection import build_live_snapshot, select_live_contests
from dk_results.logging import configure_logging
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.services.json_stable import to_stable_json
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope, production_sources_with_live_golf
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.vip_lineups import load_vips

__all__ = ["build_live_snapshot", "build_snapshot_payload", "main", "write_snapshot_payload"]

logger = logging.getLogger(__name__)

SportType = type[Sport]
SourcesOpener = Callable[[], AbstractContextManager[SnapshotSources]]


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


def _write_live_sports(
    sport_names: list[str], choices: Mapping[str, SportType], *, write_optimal_lineup: bool
) -> dict[str, int]:
    """Fetch each live sport once and write it to its sheet; map each written sport to its contest ID."""
    contest_db = ContestDatabase(str(state.contests_db_path()))
    vips = load_vips()
    processor = build_default_processor(write_optimal_lineup=write_optimal_lineup, contest_db=contest_db, vips=vips)
    dk = DraftKings()

    def fetch(sport: SportType, row: ContestRow) -> FetchedContest:
        return fetch_contest(
            sport,
            row,
            dk=dk,
            salary_dir=pathlib.Path(SALARY_DIR),
            now=datetime.datetime.now(ZoneInfo("America/New_York")),
            vips=vips,
        )

    fetched = select_live_contests(contest_db, sport_names, choices, fetch)
    for sport_name, contest in fetched.items():
        processor.write(choices[sport_name], contest)
    return {sport_name: int(contest.contest.dk_id) for sport_name, contest in fetched.items()}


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

    selected_contests = _write_live_sports(args.sport, choices, write_optimal_lineup=args.nolineups)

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
