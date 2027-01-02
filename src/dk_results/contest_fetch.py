"""Fetch one contest's DraftKings data once: salary file, standings and VIP lineups.

``fetch_contest`` is the only code that downloads and parses a contest's standings. It never queries the
contest DB: the caller chooses the ``ContestRow``. The snapshot collector and the sheet writer both read
the ``FetchedContest`` it returns, so a feed run fetches each sport once. ``fetch_with(sources)`` binds
it to a run's ``SnapshotSources``.
"""

from __future__ import annotations

import csv
import datetime
import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from zoneinfo import ZoneInfo

from dk_results.domain.contest_standings import ContestStandings, parse_contest_standings
from dk_results.domain.sport import Sport
from dk_results.entry_requests import EntryRequests
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestRow
from dk_results.vip_lineups import DkHttpPort, VipLineup, build_vip_entries, fetch_vip_lineups

if TYPE_CHECKING:
    from dk_results.services.snapshot_v3.ports import SnapshotSources
    from dk_results.stat_lines import ContestLineupRun, StatLines

logger = logging.getLogger(__name__)

CONTEST_DIR = str(repo_file("contests"))
SALARY_DIR = str(repo_file("salary"))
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
        contest_dir: str | None = None,
    ) -> list[list[str]] | None: ...


class StandingsUnavailableError(RuntimeError):
    """The standings download failed or came back empty."""


class StandsParseError(Exception):
    """The salary file and standings could not be parsed into ``ContestStandings``."""


@dataclass(frozen=True)
class FetchedContest:
    """One contest as fetched and parsed once: its sport, row, standings with slot listings, and VIP lineups.

    ``vip_fetch_reason`` is the ``vip_fetch`` log line's ``reason``: why no lineups were fetched, else
    ``not_applicable``. ``extra_stats`` is the stat line, by player name, of players read from non-VIP lineups.
    """

    sport: type[Sport]
    contest: ContestRow
    standings: ContestStandings
    vip_lineups: list[VipLineup]
    vip_fetch_reason: str = "not_applicable"
    extra_stats: Mapping[str, str] = field(default_factory=dict)


Fetch = Callable[[type[Sport], ContestRow], FetchedContest]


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
    contest_dir: str = CONTEST_DIR,
    stat_lines: StatLines | None = None,
) -> FetchedContest:
    """Download and parse ``contest``'s salary file, standings and VIP lineups.

    ``now`` (tz-aware) names the salary file. Raises ``StandingsUnavailableError`` when the standings
    download is empty and ``StandsParseError`` when they do not parse. A failed VIP lineup fetch is
    logged and leaves the contest without VIP lineups. ``stat_lines`` (the snapshot job's live contests) asks
    for VIP lineups in pairs and adds the extras' stat lines; without it each VIP is a single request.
    """
    dk_id = int(contest.dk_id)
    draft_group = contest.draft_group
    salary_file = salary_path(salary_dir, sport, now)
    if draft_group:
        logger.info("salary_download draft_group=%d", draft_group)
        dk.download_salary_csv(sport.name, draft_group, str(salary_file))

    standings_rows = dk.download_contest_rows(dk_id, timeout=30, contest_dir=contest_dir)
    if not standings_rows:
        logger.warning("Contest standings download failed or was empty for dk_id=%s; skipping.", dk_id)
        raise StandingsUnavailableError(f"Contest standings unavailable for contest_id={dk_id}")

    vip_names = list(vips)
    standings = _parse(sport, contest, salary_file, standings_rows, vip_names)
    run, entry_requests = _lineup_run(stat_lines, dk, contest, vip_names, now)
    vip_lineups, reason = _vip_lineups(sport, contest, dk, vip_names, standings, entry_requests)
    return FetchedContest(
        sport=sport,
        contest=contest,
        standings=standings,
        vip_lineups=vip_lineups,
        vip_fetch_reason=reason,
        extra_stats=_extra_stats(run, standings, vip_lineups),
    )


def _lineup_run(
    stat_lines: StatLines | None,
    dk: ContestFetchPort,
    contest: ContestRow,
    vip_names: list[str],
    now: datetime.datetime,
) -> tuple[ContestLineupRun | None, EntryRequests | None]:
    """This contest's stat-line run and how it asks for VIP lineups; neither when there are none to ask for."""
    if stat_lines is None or not vip_names or not contest.draft_group:
        return None, None
    run = stat_lines.contest(dk, int(contest.dk_id), int(contest.draft_group), now)
    return run, run.vip_requests


def _extra_stats(
    run: ContestLineupRun | None, standings: ContestStandings, vip_lineups: list[VipLineup]
) -> dict[str, str]:
    return {} if run is None else run.extra_stats(standings, vip_lineups)


def _vip_lineups(
    sport: type[Sport],
    contest: ContestRow,
    dk: ContestFetchPort,
    vip_names: list[str],
    standings: ContestStandings,
    entry_requests: EntryRequests | None,
) -> tuple[list[VipLineup], str]:
    """The VIP lineups and the ``vip_fetch`` reason; a failed fetch is logged and yields no lineups."""
    dk_id = int(contest.dk_id)
    requested = len(standings.vip_list)
    if not vip_names:
        _log_vip_fetch(sport, dk_id, requested=0, fetched=0, attempted=False, reason="empty_vip_set")
        return [], "empty_vip_set"
    if not contest.draft_group:
        logger.warning("No draft group found for sport, cannot pull VIP lineups from API.")
        _log_vip_fetch(sport, dk_id, requested=requested, fetched=0, attempted=False, reason="no_draft_group")
        return [], "no_draft_group"
    vip_entries = build_vip_entries(standings.vip_list)
    requested = len(vip_entries) or requested
    try:
        lineups = fetch_vip_lineups(
            dk_id,
            int(contest.draft_group),
            dk,
            vips=vip_names,
            vip_entries=vip_entries,
            slot_listings=standings.slot_listings,
            entry_requests=entry_requests,
        )
    except Exception:
        logger.exception("Failed VIP lineup fetch: sport=%s contest_id=%s", sport.name, dk_id)
        lineups, reason = [], "fetch_error"
    else:
        reason = "not_applicable" if lineups else "empty_vip_lineups"
    _log_vip_fetch(sport, dk_id, requested=requested, fetched=len(lineups), attempted=True, reason=reason)
    return lineups, reason


def _log_vip_fetch(
    sport: type[Sport], dk_id: int, *, requested: int, fetched: int, attempted: bool, reason: str
) -> None:
    logger.info(
        "vip_fetch sport=%s contest_id=%s requested=%d fetched=%d attempted=%s reason=%s",
        sport.name,
        dk_id,
        requested,
        fetched,
        str(attempted).lower(),
        reason,
    )


def fetch_with(sources: SnapshotSources, *, stat_lines: StatLines | None = None) -> Fetch:
    """A ``fetch(sport, row)`` reading the DraftKings port, salary dir, clock and VIPs from ``sources``."""

    def fetch(sport: type[Sport], contest: ContestRow) -> FetchedContest:
        return fetch_contest(
            sport,
            contest,
            dk=sources.dk,
            salary_dir=sources.salary_dir,
            now=sources.now,
            vips=sources.vips,
            stat_lines=stat_lines,
        )

    return fetch
