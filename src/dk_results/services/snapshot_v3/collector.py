"""Raw single-contest collector for snapshot v3."""

from __future__ import annotations

import csv
import datetime
import logging
import sqlite3
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dfs_common import state

from dk_results.domain.contest_standings import ContestStandings, parse_contest_standings
from dk_results.domain.draftables import Draftables
from dk_results.domain.sport import Sport
from dk_results.draftkings import DraftKings as Draftkings
from dk_results.draftkings.leaderboard import leaderboard_cash_cents
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3.bundle import SourceBundle, to_legacy_dict
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.contest_selection import (
    CANDIDATE_LIMIT,
    _contest_row_from_detail,
    _ResolvedContest,
)
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from dk_results.services.snapshot_v3.ports import SnapshotContestDbPort, SnapshotDkPort, SnapshotSources
from dk_results.services.snapshot_v3.source_bundle import FieldRemaining, assemble_source_bundle
from dk_results.vip_lineups import VipLineup, build_vip_entries, fetch_vip_lineups, load_vips

# FieldRemaining is imported from source_bundle and re-exported: the public name from the original path.
__all__ = ["FieldRemaining", "collect_raw_bundle", "collect_snapshot", "production_sources"]

logger = logging.getLogger(__name__)

CONTEST_DIR = str(repo_file("contests"))
SALARY_DIR = str(repo_file("salary"))
COOKIES_FILE = str(repo_file("pickled_cookies_works.txt"))


def _sport_choices() -> dict[str, type[Sport]]:
    from dk_results.domain.sport import get_sport_choices

    return {name.upper(): sport for name, sport in get_sport_choices().items()}


def _leaderboard_payout_map(payload: dict[str, Any]) -> dict[str, int]:
    results: dict[str, int] = {}
    rows = payload.get("leaderBoard")
    if not isinstance(rows, list):
        return results
    for row in rows:
        if not isinstance(row, dict):
            continue
        entry_key = row.get("entryKey") or row.get("entryId") or row.get("entry_id")
        if entry_key in (None, ""):
            continue
        payout_cents = leaderboard_cash_cents(row)
        if payout_cents is None:
            continue
        results[str(entry_key)] = payout_cents
    return results


def _resolve_selected_contest(
    *,
    contest_db: SnapshotContestDbPort | None,
    contest_id: int | None,
    candidates: list[LiveContestCandidate],
    dk: SnapshotDkPort,
) -> tuple[str, ContestRow | None]:
    if contest_id is not None:
        selected: ContestRow | None = None
        if contest_db is not None:
            selected = contest_db.get_contest_by_id(int(contest_id))
        if not selected:
            selected = _contest_row_from_detail(int(contest_id), dk.get_contest_detail(int(contest_id)))
        return "explicit_id", selected

    if contest_db is None:
        raise RuntimeError("Contest DB unavailable for primary live selection")
    # The candidates come back in selection order, so the first is the primary live contest.
    selected = contest_db.get_contest_by_id(int(candidates[0].dk_id)) if candidates else None
    return "primary_live", selected


def _select_contest(
    *,
    sport_cls: type[Sport],
    contest_db: SnapshotContestDbPort | None,
    contest_id: int | None,
    dk: SnapshotDkPort,
) -> _ResolvedContest:
    """Resolve which contest to snapshot: a full ContestRow from the DB, else from its DraftKings detail."""
    candidates: list[LiveContestCandidate] = []
    if contest_db is not None:
        candidates = contest_db.get_live_contest_candidates(
            sport_cls.name,
            entry_fee=sport_cls.sheet_min_entry_fee,
            keyword=sport_cls.keyword,
            limit=CANDIDATE_LIMIT,
        )

    mode, selected = _resolve_selected_contest(
        contest_db=contest_db, contest_id=contest_id, candidates=candidates, dk=dk
    )
    if not selected:
        raise RuntimeError(f"No contest found for sport={sport_cls.name}")
    return _ResolvedContest(mode=mode, candidates=candidates, contest=selected)


def _fetch_leaderboard_payouts(dk: SnapshotDkPort, dk_id: Any) -> dict[str, int]:
    """Read the leaderboard payout map, returning an empty map on any failure."""
    try:
        leaderboard_payload = dk.get_leaderboard(int(dk_id))
        if isinstance(leaderboard_payload, dict):
            return _leaderboard_payout_map(leaderboard_payload)
    except Exception:
        logger.warning("leaderboard payout lookup failed for contest_id=%s", dk_id, exc_info=True)
    return {}


def _fetch_matchups(dk: SnapshotDkPort, draft_group: Any) -> dict[str, str | None]:
    """Read the draftable ID -> Matchup lookup, returning an empty lookup on any failure."""
    if not draft_group:
        return {}
    try:
        return Draftables.from_payload(dk.get_draftables(int(draft_group))).matchups_by_draftable_id()
    except Exception:
        logger.warning("draftables matchup lookup failed for draft_group=%s", draft_group, exc_info=True)
    return {}


def _open_contest_db() -> ContestDatabase | None:
    """The contest DB at the configured state path; None when no path is configured or it fails to open."""
    try:
        return ContestDatabase(str(state.contests_db_path()))
    except (RuntimeError, OSError, sqlite3.Error):
        return None


def _system_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.UTC)


@contextmanager
def production_sources(
    *, dk: SnapshotDkPort | None = None, live_golf: LiveGolfSource | None = None
) -> Generator[SnapshotSources]:
    """Today's production sources: the only code that opens the contest DB, which it closes on exit.

    The contest DB is None when no state path is configured or it fails to open. ``dk`` defaults to the
    real DraftKings client; the clock is the system clock, the salary dir and VIP list the configured ones.
    ``live_golf`` is carried as given: without one there is no Live golf and no DataGolf request.
    """
    contest_db = _open_contest_db()
    try:
        yield SnapshotSources(
            dk=Draftkings() if dk is None else dk,
            contest_db=contest_db,
            now=_system_now,
            salary_dir=Path(SALARY_DIR),
            vips=tuple(load_vips()),
            live_golf=live_golf,
        )
    finally:
        if contest_db is not None:
            contest_db.close()


def _download_standings_rows(dk: SnapshotDkPort, dk_id: Any) -> list[list[str]]:
    standings_rows = dk.download_contest_rows(
        int(dk_id),
        timeout=30,
        cookies_dump_file=COOKIES_FILE,
        contest_dir=CONTEST_DIR,
    )
    if not standings_rows:
        raise RuntimeError(f"Contest standings unavailable for contest_id={dk_id}")
    return standings_rows


def _fetch_vip_lineups_for_contest(
    dk: SnapshotDkPort,
    dk_id: Any,
    draft_group: Any,
    vips: list[str],
    vip_entries: dict[str, dict[str, Any]],
    player_salary_map: dict[str, int],
) -> list[VipLineup]:
    """Fetch the VIP lineups; none without a draft group."""
    if not draft_group:
        return []
    return fetch_vip_lineups(
        int(dk_id),
        int(draft_group),
        dk,
        vips=vips,
        vip_entries=vip_entries,
        player_salary_map=player_salary_map,
    )


def _parse_contest_standings(
    *,
    sport_cls: type[Sport],
    salary_path: str,
    standings_rows: list[list[str]],
    positions_paid: Any,
    vips: list[str],
) -> ContestStandings:
    with open(salary_path, newline="", encoding="utf-8") as salary_file:
        salary_rows = list(csv.reader(salary_file))
    return parse_contest_standings(sport_cls, salary_rows, standings_rows, positions_paid=positions_paid, vips=vips)


def _collect_from_sources(
    *,
    sport: str,
    contest_id: int | None,
    standings_limit: int,
    sources: SnapshotSources,
) -> SourceBundle:
    sport_cls = _sport_choices()[sport.upper()]
    dk = sources.dk
    resolved = _select_contest(sport_cls=sport_cls, contest_db=sources.contest_db, contest_id=contest_id, dk=dk)
    dk_id = resolved.contest.dk_id
    draft_group = resolved.contest.draft_group
    logger.info("selected contest id=%s mode=%s", dk_id, resolved.mode)

    now_et = sources.now().astimezone(ZoneInfo("America/New_York"))
    salary_path = str(sources.salary_dir / f"DKSalaries_{sport_cls.name}_{now_et:%A}.csv")
    if draft_group:
        dk.download_salary_csv(sport_cls.name, draft_group, salary_path)
    matchups = _fetch_matchups(dk, draft_group)

    standings_rows = _download_standings_rows(dk, dk_id)
    leaderboard_payout_by_entry = _fetch_leaderboard_payouts(dk, dk_id)

    results = _parse_contest_standings(
        sport_cls=sport_cls,
        salary_path=salary_path,
        standings_rows=standings_rows,
        positions_paid=resolved.contest.positions_paid,
        vips=list(sources.vips),
    )

    vip_entries = build_vip_entries(results.vip_list)
    player_salary_map = {name: player.salary for name, player in results.players.items()}
    vip_lineups = _fetch_vip_lineups_for_contest(
        dk, dk_id, draft_group, list(sources.vips), vip_entries, player_salary_map
    )

    return assemble_source_bundle(
        sport_cls=sport_cls,
        resolved=resolved,
        results=results,
        vip_lineups=vip_lineups,
        matchups=matchups,
        leaderboard_payout_by_entry=leaderboard_payout_by_entry,
        standings_limit=standings_limit,
        live_golf=sources.live_golf,
    )


def collect_snapshot(
    *,
    sport: str,
    contest_id: int | None = None,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    sources: SnapshotSources | None = None,
) -> SourceBundle:
    """Collect one contest's ``SourceBundle`` from ``sources``.

    None builds today's production sources, which have no Live golf.
    """
    with ExitStack() as stack:
        if sources is None:
            sources = stack.enter_context(production_sources())
        return _collect_from_sources(
            sport=sport, contest_id=contest_id, standings_limit=standings_limit, sources=sources
        )


def collect_raw_bundle(
    *,
    sport: str,
    contest_id: int | None = None,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
) -> dict[str, Any]:
    """Compatibility wrapper returning the bundle as a mapping."""

    return to_legacy_dict(collect_snapshot(sport=sport, contest_id=contest_id, standings_limit=standings_limit))
