"""Choose each sport's contest for a live snapshot, fetch it once, and build the snapshot from it.

Live picks, completed-contest fills and ``--contest-id`` differ only in how the ``ContestRow`` is
chosen; ``fetch_contest`` then fetches it, the collector builds the sport's section from that, and the
writer follows (a live pick only). ``upcoming_contests`` sits beside them, read from the DB alone.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from functools import partial
from typing import Any

from dfs_common import state

from dk_results.contest_fetch import Fetch, FetchedContest, StandingsUnavailableError, StandsParseError, fetch_with
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.feed.completed_cache import CachedDraftKings, CompletedContestCache
from dk_results.feed.default_writer import build_default_processor
from dk_results.feed.upcoming import just_started, upcoming_contests
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope, production_sources_with_live_golf
from dk_results.services.snapshot_v3.ports import SnapshotDkPort, SnapshotSources
from dk_results.sport_processor import SportProcessor

logger = logging.getLogger(__name__)

SportType = type[Sport]
SourcesOpener = Callable[[], AbstractContextManager[SnapshotSources]]


def _log_contest_selection(selected: Mapping[str, Any], idle: list[str], failed: list[str], *, requested: int) -> None:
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


def _fetch_or_skip(
    sport_name: str, sport: SportType, row: ContestRow, fetch: Fetch, failed: list[str]
) -> FetchedContest | None:
    """``fetch(sport, row)``, or None when the sport is skipped: unavailable or unparseable standings, or an error."""
    try:
        return fetch(sport, row)
    except (StandingsUnavailableError, StandsParseError):
        return None
    except Exception:
        logger.exception("contest_selection sport=%s failed unexpectedly; skipping it", sport_name)
        failed.append(sport_name)
        return None


def _partition_live_contests(
    contest_db: ContestDatabase,
    sport_names: list[str],
    choices: Mapping[str, SportType],
    fetch: Fetch,
    now: datetime.datetime,
) -> tuple[dict[str, FetchedContest], list[str], list[str], dict[str, ContestRow]]:
    """Fetch each sport's live contest; return (fetched, idle, failed, unfetched) sports.

    ``unfetched`` holds the live contest of each sport whose fetch gave nothing. Only a sport with no
    live contest is idle. A sport whose standings were unavailable/unparseable,
    or that raised an unexpected error (logged with its traceback and returned in ``failed``), is
    neither fetched nor idle, so one bad sport degrades that sport only.
    """
    fetched: dict[str, FetchedContest] = {}
    idle: list[str] = []
    failed: list[str] = []
    unfetched: dict[str, ContestRow] = {}
    for sport_name in sport_names:
        sport = choices[sport_name]
        picked = contest_db.get_live_contest(sport.name, sport.sheet_min_entry_fee, sport.keyword, now=now)
        row = _contest_row(sport, picked[0] if picked else None, contest_db)
        if row is None:
            idle.append(sport_name)
        elif (contest := _fetch_or_skip(sport_name, sport, row, fetch, failed)) is not None:
            fetched[sport_name] = contest
        else:
            unfetched[sport_name] = row
    return fetched, idle, failed, unfetched


def _contest_row(sport: SportType, dk_id: int | None, contest_db: ContestDatabase) -> ContestRow | None:
    """The full row of the contest the DB picked for ``sport``; a pick with no row is logged and dropped."""
    if dk_id is None:
        return None
    row = contest_db.get_contest_by_id(int(dk_id))
    if row is None:
        logger.warning("contest_selection sport=%s dk_id=%s has no contest row; skipping it", sport.name, dk_id)
    return row


def _select_live(
    contest_db: ContestDatabase,
    sport_names: list[str],
    choices: Mapping[str, SportType],
    fetch: Fetch,
    now: datetime.datetime,
) -> tuple[dict[str, FetchedContest], list[str], list[str], dict[str, ContestRow]]:
    """Fetch each sport's live contest and log the selection; return what ``_partition_live_contests`` does."""
    live, idle, failed, unfetched = _partition_live_contests(contest_db, sport_names, choices, fetch, now)
    _log_contest_selection(live, idle, failed, requested=len(sport_names))
    return live, idle, failed, unfetched


def select_live_contests(
    contest_db: ContestDatabase,
    sport_names: list[str],
    choices: Mapping[str, SportType],
    fetch: Fetch,
    now: datetime.datetime,
) -> dict[str, FetchedContest]:
    """Fetch each sport's live contest; the database decides which are live.

    A sport with no live contest (or unavailable/unparseable standings) is skipped (an unexpected
    error is logged and skipped too), so one bad sport degrades that sport only. Idle sports are the
    normal case, so they are reported in one summary line (and one DEBUG line naming them) rather
    than logged individually.
    """
    return _select_live(contest_db, sport_names, choices, fetch, now)[0]


def _recently_completed_contests(
    contest_db: ContestDatabase,
    idle: list[str],
    choices: Mapping[str, SportType],
    now: datetime.datetime,
    fetch: Fetch,
    failed: list[str],
) -> dict[str, FetchedContest]:
    """Fetch the primary contest completed inside the completion window of each sport in ``idle``."""
    filled: dict[str, FetchedContest] = {}
    for sport_name in idle:
        sport = choices[sport_name]
        picked = contest_db.get_recently_completed_contest(
            sport.name, sport.sheet_min_entry_fee, sport.keyword, now=now
        )
        row = _contest_row(sport, picked[0] if picked else None, contest_db)
        if row is not None and (contest := _fetch_or_skip(sport_name, sport, row, fetch, failed)) is not None:
            filled[sport_name] = contest
    if filled:
        logger.info("contest_selection completed_in_window=%s", ",".join(filled))
    return filled


def _nothing_to_publish(fetched: Mapping[str, FetchedContest], upcoming: Mapping[str, Any], lost: set[str]) -> bool:
    """Whether to keep the last snapshot: nothing was fetched, and there is no upcoming contest to show or a
    live contest past its waiting window (``lost``) was unavailable."""
    return not fetched and (not upcoming or bool(lost))


class _CompletedFills:
    """The DraftKings port of each completed-contest fill, behind ``cache`` (None: no cache, plain fetches)."""

    def __init__(self, cache: CompletedContestCache | None, sources: SnapshotSources) -> None:
        self._cache = cache
        self._sources = sources
        self._wrapped: dict[int, CachedDraftKings] = {}

    @classmethod
    def start(
        cls, cache: CompletedContestCache | None, sources: SnapshotSources, now: datetime.datetime
    ) -> _CompletedFills:
        """Fills over ``cache`` (default: under ``DFS_STATE_DIR``), after dropping its entries past the window."""
        cache = cache or CompletedContestCache.from_state_dir()
        if cache is not None:
            cache.purge(now)
        return cls(cache, sources)

    def fetch(self, sport: SportType, row: ContestRow) -> FetchedContest:
        if self._cache is not None:
            self._wrapped[int(row.dk_id)] = self._cache.wrap(self._sources.dk, row)
        return fetch_with(self._sources_for(int(row.dk_id), self._sources))(sport, row)

    def _sources_for(self, dk_id: int, sources: SnapshotSources) -> SnapshotSources:
        wrapped = self._wrapped.get(dk_id)
        return sources if wrapped is None else dataclasses.replace(sources, dk=wrapped)

    def collect(
        self,
        sources: SnapshotSources,
        contest: FetchedContest,
        *,
        filled: bool,
        sport: str,
        contest_id: int | None,
        standings_limit: int,
    ) -> SourceBundle:
        """The collector's bundle for ``contest``; a filled one's responses are saved once its section is built."""
        if not filled:
            return collect_snapshot(
                sources=sources, fetched=contest, sport=sport, contest_id=contest_id, standings_limit=standings_limit
            )
        dk_id = int(contest.contest.dk_id)
        bundle = collect_snapshot(
            sources=self._sources_for(dk_id, sources),
            fetched=contest,
            sport=sport,
            contest_id=contest_id,
            standings_limit=standings_limit,
        )
        if (wrapped := self._wrapped.get(dk_id)) is not None:
            wrapped.commit()
        return bundle


def build_live_snapshot(
    sport_names: list[str],
    *,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    producer_commit: str | None = None,
    processor: SportProcessor | None = None,
    contest_db: ContestDatabase | None = None,
    now: datetime.datetime,
    open_sources: SourcesOpener | None = None,
    dk: SnapshotDkPort | None = None,
    completed_cache: CompletedContestCache | None = None,
) -> dict[str, Any] | None:
    """Fetch each sport's contest once and build a multi-sport snapshot envelope from it.

    The envelope also carries each sport's ``upcoming_contests`` entry (ADR-0024), so it may have no
    sport payload at all. Returns ``None`` when there is neither, and also when nothing was fetched
    while a contest past its waiting window was unavailable, which leaves the last snapshot in place.
    A sport whose just-started contest has no live data yet is filled like an idle one.

    A sport with no live contest is filled from its
    primary ``COMPLETED`` contest still inside the completion window (ADR-0015); a live contest in
    the same sport always wins. ``now`` (tz-aware, read once by the entry point) picks the completion window
    and names the salary files.
    ``open_sources`` replaces the production sources the build reads through (the replay test).

    The writer (``processor``) writes each live sport once, after the envelope is built or its build
    failed (the error then propagates), so neither blocks the other. A completed-contest fill is neither
    written nor announced. Its DraftKings responses are saved by ``completed_cache`` (default: under
    ``DFS_STATE_DIR``) and served on later runs; a live contest never is. ``dk`` replaces only the
    DraftKings client, in the default sources (``--record-dk`` passes its recorder).
    """
    choices = get_sport_choices()
    contest_db = contest_db or ContestDatabase(str(state.contests_db_path()))
    processor = processor if processor is not None else build_default_processor(now=now, contest_db=contest_db)
    open_sources = open_sources or partial(production_sources_with_live_golf, now, dk)
    with open_sources() as sources:
        run_sources = dataclasses.replace(sources, now=now)
        fills = _CompletedFills.start(completed_cache, run_sources, now)
        live, idle, failed, unfetched = _select_live(contest_db, sport_names, choices, fetch_with(run_sources), now)
        waiting = just_started(unfetched, now)
        completed = _recently_completed_contests(contest_db, idle + list(waiting), choices, now, fills.fetch, failed)
        fetched = {**live, **completed}
        upcoming = upcoming_contests(contest_db, choices, sport_names, waiting, now)
        if _nothing_to_publish(fetched, upcoming, unfetched.keys() - waiting.keys()):
            return None

        def collect(*, sport: str, contest_id: int | None, standings_limit: int) -> SourceBundle:
            return fills.collect(
                sources,
                fetched[sport],
                filled=sport in completed,
                sport=sport,
                contest_id=contest_id,
                standings_limit=standings_limit,
            )

        try:
            return build_snapshot_v3_envelope(
                {name: int(contest.contest.dk_id) for name, contest in fetched.items()},
                standings_limit=standings_limit,
                producer_commit=producer_commit,
                collector=collect,
                upcoming_contests=upcoming,
            )
        finally:
            for contest in live.values():
                processor.write(contest)
