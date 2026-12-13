"""Fetch one contest's DraftKings data once: salary file, standings and VIP lineups.

``fetch_contest`` is the only code that downloads and parses a contest's standings. It never queries the
contest DB: the caller chooses the ``ContestRow``. The snapshot collector and the sheet writer both read
the ``FetchedContest`` it returns, so a feed run fetches each sport once.
"""

from __future__ import annotations

import csv
import datetime
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from zoneinfo import ZoneInfo

from dk_results.domain.contest_standings import ContestStandings, parse_contest_standings
from dk_results.domain.sport import Sport
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestRow
from dk_results.vip_lineups import DkHttpPort, VipLineup, build_vip_entries, fetch_vip_lineups

logger = logging.getLogger(__name__)

CONTEST_DIR = str(repo_file("contests"))
SALARY_DIR = str(repo_file("salary"))
COOKIES_FILE = str(repo_file("pickled_cookies_works.txt"))
_EASTERN = ZoneInfo("America/New_York")


class ContestFetchPort(DkHttpPort, Protocol):
    """The DraftKings calls ``fetch_contest`` makes: the salary file, the standings and the VIP entries."""

    def download_salary_csv(self, sport: str, draft_group: int, filename: str, /) -> None: ...
    def download_contest_rows(
        self,
        contest_id: int,
        /,
        *,
        timeout: int = 30,
        cookies_dump_file: str | None = None,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None: ...


class StandingsUnavailableError(RuntimeError):
    """The standings download failed or came back empty."""


class StandsParseError(Exception):
    """The salary file and standings could not be parsed into ``ContestStandings``."""


@dataclass(frozen=True)
class FetchedContest:
    """One contest as fetched and parsed once: its row, its standings with slot listings, and its VIP lineups."""

    contest: ContestRow
    standings: ContestStandings
    vip_lineups: list[VipLineup]


def salary_path(salary_dir: Path, sport: type[Sport], now: datetime.datetime) -> Path:
    """The salary file for ``sport`` on the Eastern-time weekday of ``now`` (tz-aware)."""
    return salary_dir / f"DKSalaries_{sport.name}_{now.astimezone(_EASTERN):%A}.csv"


def _parse(
    sport: type[Sport], contest: ContestRow, salary_file: Path, standings_rows: list[list[str]], vips: list[str]
) -> ContestStandings:
    try:
        with open(salary_file, encoding="utf-8-sig", newline="") as fp:
            salary_rows = list(csv.reader(fp))
        return parse_contest_standings(
            sport, salary_rows, standings_rows, positions_paid=contest.positions_paid, vips=vips
        )
    except Exception as err:
        logger.exception("Failed to parse contest standings: sport=%s contest_id=%s", sport.name, contest.dk_id)
        raise StandsParseError(sport.name) from err


def fetch_contest(
    sport: type[Sport],
    contest: ContestRow,
    *,
    dk: ContestFetchPort,
    salary_dir: Path,
    now: datetime.datetime,
    vips: Sequence[str],
    cookies_file: str = COOKIES_FILE,
    contest_dir: str = CONTEST_DIR,
) -> FetchedContest:
    """Download and parse ``contest``'s salary file, standings and VIP lineups.

    ``now`` (tz-aware) names the salary file. Raises ``StandingsUnavailableError`` when the standings
    download is empty and ``StandsParseError`` when they do not parse.
    """
    dk_id = int(contest.dk_id)
    draft_group = contest.draft_group
    salary_file = salary_path(salary_dir, sport, now)
    if draft_group:
        logger.info("salary_download draft_group=%d", draft_group)
        dk.download_salary_csv(sport.name, draft_group, str(salary_file))

    standings_rows = dk.download_contest_rows(
        dk_id, timeout=30, cookies_dump_file=cookies_file, contest_dir=contest_dir
    )
    if not standings_rows:
        logger.warning("Contest standings download failed or was empty for dk_id=%s; skipping.", dk_id)
        raise StandingsUnavailableError(f"Contest standings unavailable for contest_id={dk_id}")

    vip_names = list(vips)
    standings = _parse(sport, contest, salary_file, standings_rows, vip_names)
    vip_lineups: list[VipLineup] = []
    attempted = bool(draft_group and vip_names)
    if attempted:
        vip_lineups = fetch_vip_lineups(
            dk_id,
            int(draft_group),
            dk,
            vips=vip_names,
            vip_entries=build_vip_entries(standings.vip_list),
            slot_listings=standings.slot_listings,
        )
    logger.info(
        "vip_fetch sport=%s contest_id=%s requested=%d fetched=%d attempted=%s",
        sport.name,
        dk_id,
        len(standings.vip_list),
        len(vip_lineups),
        str(attempted).lower(),
    )
    return FetchedContest(contest=contest, standings=standings, vip_lineups=vip_lineups)
