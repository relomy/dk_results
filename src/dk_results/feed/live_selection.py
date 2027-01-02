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
from dk_results.feed.published import HOLD_WINDOW, SnapshotReader, holds_live_data
from dk_results.feed.upcoming import WAITING_WINDOW, started_within, upcoming_contests
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.pipeline import build_snapshot_v3_envelope, production_sources_with_live_golf
from dk_results.services.snapshot_v3.ports import SnapshotDkPort, SnapshotSources
from dk_results.sport_processor import SportProcessor
from dk_results.stat_lines import StatLines

logger = logging.getLogger(__name__)

SportType = type[Sport]
SourcesOpener = Callable[[], AbstractContextManager[SnapshotSources]]


@dataclasses.dataclass(frozen=True)
class _LivePicks:
    """What fetching each sport's live contest gave. ``unfetched`` holds the live contest of each sport whose
    fetch gave nothing; ``idle`` the sports with no live contest."""

    fetched: dict[str, FetchedContest]
    idle: list[str]
    failed: list[str]
    unfetched: dict[str, ContestRow]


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
    sport_name: str, sport: SportType, row: ContestRow, fetch: Fetch
) -> tuple[FetchedContest | None, bool]:
    """``fetch(sport, row)`` and whether it raised an unexpected error. The contest is None when the sport is
    skipped: unavailable or unparseable standings, or that error."""
    try:
        return fetch(sport, row), False
    except (StandingsUnavailableError, StandsParseError):
        return None, False
    except Exception:
        logger.exception("contest_selection sport=%s failed unexpectedly; skipping it", sport_name)
        return None, True


def _live_row(sport: SportType, contest_db: ContestDatabase, now: datetime.datetime) -> ContestRow | None:
    """The full row of the sport's live contest."""
    picked = contest_db.get_live_contest(sport.name, sport.sheet_min_entry_fee, sport.keyword, now=now)
    return _contest_row(sport, picked[0] if picked else None, contest_db)


def _partition_live_contests(
    contest_db: ContestDatabase,
    sport_names: list[str],
    choices: Mapping[str, SportType],
    fetch: Fetch,
    now: datetime.datetime,
) -> _LivePicks:
    """Fetch each sport's live contest.

    Only a sport with no live contest is idle. A sport whose standings were unavailable/unparseable,
    or that raised an unexpected error (logged with its traceback and returned in ``failed``), is
    neither fetched nor idle, so one bad sport degrades that sport only.
    """
    fetched: dict[str, FetchedContest] = {}
    idle: list[str] = []
    failed: list[str] = []
    unfetched: dict[str, ContestRow] = {}
    for sport_name in sport_names:
        sport = choices[sport_name]
        row = _live_row(sport, contest_db, now)
        if row is None:
            idle.append(sport_name)
            continue
        contest, errored = _fetch_or_skip(sport_name, sport, row, fetch)
        if contest is not None:
            fetched[sport_name] = contest
        else:
            unfetched[sport_name] = row
        if errored:
            failed.append(sport_name)
    return _LivePicks(fetched, idle, failed, unfetched)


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
) -> _LivePicks:
    """Fetch each sport's live contest and log the selection."""
    picks = _partition_live_contests(contest_db, sport_names, choices, fetch, now)
    _log_contest_selection(picks.fetched, picks.idle, picks.failed, requested=len(sport_names))
    return picks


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
    return _select_live(contest_db, sport_names, choices, fetch, now).fetched


def _completed_row(sport: SportType, contest_db: ContestDatabase, now: datetime.datetime) -> ContestRow | None:
    """The full row of the sport's primary contest completed inside the completion window."""
    picked = contest_db.get_recently_completed_contest(sport.name, sport.sheet_min_entry_fee, sport.keyword, now=now)
    return _contest_row(sport, picked[0] if picked else None, contest_db)


def _recently_completed_contests(
    contest_db: ContestDatabase,
    sport_names: list[str],
    choices: Mapping[str, SportType],
    now: datetime.datetime,
    fetch: Fetch,
) -> tuple[dict[str, FetchedContest], set[str]]:
    """Fetch each sport's primary contest completed inside the completion window.

    Also returns the sports whose contest could not be fetched.
    """
    filled: dict[str, FetchedContest] = {}
    unreadable: set[str] = set()
    for sport_name in sport_names:
        sport = choices[sport_name]
        row = _completed_row(sport, contest_db, now)
        if row is None:
            continue
        contest, _errored = _fetch_or_skip(sport_name, sport, row, fetch)
        if contest is not None:
            filled[sport_name] = contest
        else:
            unreadable.add(sport_name)
    if filled:
        logger.info("contest_selection completed_in_window=%s", ",".join(filled))
    return filled, unreadable


def _nothing_to_publish(
    fetched: Mapping[str, FetchedContest], upcoming: Mapping[str, Any], unreadable: set[str]
) -> bool:
    """Whether to keep the last snapshot: nothing was fetched, and there is no upcoming contest to show or a
    sport in ``unreadable`` had a contest the last snapshot may hold."""
    return not fetched and (not upcoming or bool(unreadable))


@dataclasses.dataclass(frozen=True)
class _Contents:
    """What a snapshot is built from: live and completed-contest fills by sport, and the upcoming section."""

    live: dict[str, FetchedContest]
    completed: dict[str, FetchedContest]
    upcoming: dict[str, dict[str, Any]]


def _choose_contents(
    contest_db: ContestDatabase,
    sport_names: list[str],
    choices: Mapping[str, SportType],
    now: datetime.datetime,
    fetch_live: Fetch,
    fetch_completed: Fetch,
    last_published: SnapshotReader | None,
) -> _Contents | None:
    """Choose and fetch the snapshot's contests; ``None`` to leave the last snapshot in place."""
    picks = _select_live(contest_db, sport_names, choices, fetch_live, now)
    failed_live = not picks.fetched and bool(picks.unfetched)
    if failed_live and last_published is not None and holds_live_data(last_published, contest_db, now):
        logger.warning("contest_selection no live data; keeping the last published snapshot")
        return None
    waiting = started_within(picks.unfetched, WAITING_WINDOW, now)
    completed, unreadable = _recently_completed_contests(
        contest_db, picks.idle + list(waiting), choices, now, fetch_completed
    )
    unreadable |= set(started_within(picks.unfetched, HOLD_WINDOW, now)) - waiting.keys()
    upcoming = upcoming_contests(contest_db, choices, sport_names, waiting, now)
    if _nothing_to_publish({**picks.fetched, **completed}, upcoming, unreadable):
        return None
    return _Contents(picks.fetched, completed, upcoming)


class _CompletedFills:
    """The DraftKings port of each completed-contest fill, behind ``cache`` (None: no cache, plain fetches)."""

    def __init__(
        self, cache: CompletedContestCache | None, sources: SnapshotSources, stat_lines: StatLines | None = None
    ) -> None:
        self._cache = cache
        # The final read goes past the cache: it saves whole responses, which name users.
        self._stat_lines = None if stat_lines is None else stat_lines.completed_fills(sources.dk)
        self._sources = sources
        self._wrapped: dict[int, CachedDraftKings] = {}

    @classmethod
    def start(
        cls,
        cache: CompletedContestCache | None,
        sources: SnapshotSources,
        now: datetime.datetime,
        stat_lines: StatLines | None = None,
    ) -> _CompletedFills:
        """Fills over ``cache`` (default: under ``DFS_STATE_DIR``), after dropping its entries past the window."""
        cache = cache or CompletedContestCache.from_state_dir()
        if cache is not None:
            cache.purge(now)
        return cls(cache, sources, stat_lines)

    def fetch(self, sport: SportType, row: ContestRow) -> FetchedContest:
        if self._cache is not None:
            self._wrapped[int(row.dk_id)] = self._cache.wrap(self._sources.dk, row)
        sources = self._sources_for(int(row.dk_id), self._sources)
        return fetch_with(sources, stat_lines=self._stat_lines)(sport, row)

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
    last_published: SnapshotReader | None = None,
    stat_lines: StatLines | None = None,
) -> dict[str, Any] | None:
    """Fetch each sport's contest once and build a multi-sport snapshot envelope from it.

    The envelope also carries each sport's ``upcoming_contests`` entry (ADR-0024), so it may have no
    sport payload at all. Returns ``None``, leaving the last snapshot in place, when there is neither, or
    when nothing was fetched and a completed contest, or a live one past its waiting window and within
    ``HOLD_WINDOW``, could not be read. It also does when no live fetch succeeded and ``last_published``
    (the feed's last snapshot; None: nothing to protect) holds live data this run could not refresh.

    A sport with no live contest, or whose just-started one has no live data yet, is filled from its primary
    ``COMPLETED`` contest still inside the completion window (ADR-0015); live data for a contest in the same
    sport always wins. ``now`` (tz-aware, read once by the entry point) picks the completion window and names
    the salary files.
    ``open_sources`` replaces the production sources the build reads through (the replay test).

    The writer (``processor``) writes each live sport once, after the envelope is built or its build
    failed (the error then propagates), so neither blocks the other. A completed-contest fill is neither
    written nor announced. Its DraftKings responses are saved by ``completed_cache`` (default: under
    ``DFS_STATE_DIR``) and served on later runs; a live contest never is. ``dk`` replaces only the
    DraftKings client, in the default sources (``--record-dk`` passes its recorder). ``stat_lines`` adds the
    extras' stat lines to live contests, and their final read to completed ones.
    """
    choices = get_sport_choices()
    contest_db = contest_db or ContestDatabase(str(state.contests_db_path()))
    processor = processor if processor is not None else build_default_processor(now=now, contest_db=contest_db)
    open_sources = open_sources or partial(production_sources_with_live_golf, now, dk)
    with open_sources() as sources:
        run_sources = dataclasses.replace(sources, now=now)
        fills = _CompletedFills.start(completed_cache, run_sources, now, stat_lines)
        contents = _choose_contents(
            contest_db,
            sport_names,
            choices,
            now,
            fetch_with(run_sources, stat_lines=stat_lines),
            fills.fetch,
            last_published,
        )
        if contents is None:
            return None
        fetched = {**contents.live, **contents.completed}

        def collect(*, sport: str, contest_id: int | None, standings_limit: int) -> SourceBundle:
            return fills.collect(
                sources,
                fetched[sport],
                filled=sport in contents.completed,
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
                upcoming_contests=contents.upcoming,
            )
        finally:
            for contest in contents.live.values():
                processor.write(contest)
