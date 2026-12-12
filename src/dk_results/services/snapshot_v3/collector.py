"""Raw single-contest collector for snapshot v3."""

from __future__ import annotations

import csv
import datetime
import logging
import sqlite3
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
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
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.contest_selection import (
    CANDIDATE_LIMIT,
    _contest_row_from_detail,
    _ResolvedContest,
)
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource, production_live_golf
from dk_results.services.snapshot_v3.ports import SnapshotContestDbPort, SnapshotDkPort, SnapshotSources
from dk_results.services.snapshot_v3.source_bundle import (
    FieldRemaining,
    _assemble_source_bundle,
    _build_source_metrics,
    _build_vip_points_by_entry,
)
from dk_results.services.snapshot_v3.vip_normalize import (
    _build_unique_name_to_player_key_from_vip_lineups,
    _merge_unique_name_to_player_keys,
    _normalize_ownership_top_lists,
    _normalize_players,
    _normalize_vip_lineup_rows,
)
from dk_results.vip_lineups import build_vip_entries, fetch_vip_lineups, load_vips, scorecard_facts_by_draftable_id

# FieldRemaining is imported from source_bundle and re-exported: the public name from the original path.
__all__ = ["CollectedSnapshot", "FieldRemaining", "collect_raw_bundle", "collect_snapshot", "production_sources"]

logger = logging.getLogger(__name__)

CONTEST_DIR = str(repo_file("contests"))
SALARY_DIR = str(repo_file("salary"))
COOKIES_FILE = str(repo_file("pickled_cookies_works.txt"))


@dataclass(frozen=True)
class CollectedSnapshot:
    """Normalized collection result crossing into snapshot derivation/building."""

    bundle: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return dict(self.bundle)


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
    ``live_golf`` is the build's shared source; it defaults to a new one over DataGolf.
    """
    contest_db = _open_contest_db()
    try:
        yield SnapshotSources(
            dk=Draftkings() if dk is None else dk,
            contest_db=contest_db,
            now=_system_now,
            salary_dir=Path(SALARY_DIR),
            vips=load_vips(),
            live_golf=production_live_golf() if live_golf is None else live_golf,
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
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """Fetch the VIP lineups as dict rows, plus the pool facts their Scorecards carry by draftable id."""
    if not draft_group:
        return [], {}
    lineups = fetch_vip_lineups(
        int(dk_id),
        int(draft_group),
        dk,
        vips=vips,
        vip_entries=vip_entries,
        player_salary_map=player_salary_map,
    )
    # The fetcher returns typed VipLineup objects; normalization works on dict rows.
    return [lineup.to_dict() for lineup in lineups], scorecard_facts_by_draftable_id(lineups)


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


def _add_live_golf(
    players: list[dict[str, Any]], sport_cls: type[Sport], live_golf: LiveGolfSource | None
) -> list[dict[str, Any]]:
    """Golf pool rows with their Live golf; any other sport's rows unchanged, and no DataGolf request."""
    if live_golf is None or sport_cls.get_draftkings_sport() != "GOLF":
        return players
    return live_golf.add_to(players)


def _live_cut_section(players: list[dict[str, Any]], live_golf: LiveGolfSource | None) -> dict[str, Any]:
    """``{"live_cut": ...}`` to merge beside golf pool rows that carry Live golf, else nothing."""
    live_cut = None if live_golf is None else live_golf.live_cut(players)
    return {} if live_cut is None else {"live_cut": live_cut}


def _collect_from_sources(
    *,
    sport: str,
    contest_id: int | None,
    standings_limit: int,
    sources: SnapshotSources,
) -> dict[str, Any]:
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
        vips=sources.vips,
    )

    vip_entries = build_vip_entries(results.vip_list)
    player_salary_map = {name: player.salary for name, player in results.players.items()}
    vip_lineups, scorecard_facts = _fetch_vip_lineups_for_contest(
        dk, dk_id, draft_group, sources.vips, vip_entries, player_salary_map
    )

    vip_lookup = {vip.name for vip in results.vip_list}
    vip_points_by_entry = _build_vip_points_by_entry(vip_lineups, results.vip_list)

    metrics = _build_source_metrics(
        results,
        leaderboard_payout_by_entry=leaderboard_payout_by_entry,
        vip_lookup=vip_lookup,
        vip_points_by_entry=vip_points_by_entry,
        matchups=matchups,
        scorecard_facts=scorecard_facts,
        standings_limit=standings_limit,
    )

    players = _add_live_golf(metrics["players"], sport_cls, sources.live_golf)
    source_bundle = _assemble_source_bundle(
        sport_cls=sport_cls,
        resolved=resolved,
        dk_id=dk_id,
        draft_group=draft_group,
        cash_line=metrics["cash_line"],
        vip_lineups=vip_lineups,
        players=players,
        ownership_remaining_total=metrics["ownership_remaining_total"],
        field_remaining=metrics["field_remaining"],
        vip_remaining_by_entry_key=metrics["vip_remaining_by_entry_key"],
        vip_remaining_is_partial_by_entry_key=metrics["vip_remaining_is_partial_by_entry_key"],
        avg_salary_per_player_remaining=metrics["avg_salary_per_player_remaining"],
        non_cashing_user_count=results.non_cashing_users,
        non_cashing_avg_pmr=results.non_cashing_avg_pmr,
        watchlist_entries=metrics["watchlist_entries"],
        top_remaining_players=metrics["top_remaining_players"],
        train_clusters=metrics["train_clusters"],
        standings=metrics["standings"],
        truncation=metrics["truncation"],
    )
    return {**source_bundle, **_live_cut_section(players, sources.live_golf)}


def _carried_live_cut(raw: dict[str, Any]) -> dict[str, Any]:
    return {"live_cut": raw["live_cut"]} if "live_cut" in raw else {}


def _build_collected_bundle(
    raw: dict[str, Any],
    *,
    standings: list[dict[str, Any]],
    players: list[dict[str, Any]],
    ownership: dict[str, Any],
    vip_lineups: list[dict[str, Any]],
    train_clusters: list[dict[str, Any]],
) -> dict[str, Any]:
    selection = dict(raw.get("selection") or {})
    return {
        "sport": raw.get("sport"),
        "contest": dict(raw.get("contest") or {}),
        "selected_contest_id": selection.get("selected_contest_id"),
        "selection_reason": selection.get("reason"),
        "candidates": list(raw.get("candidates") or []),
        "cash_line": dict(raw.get("cash_line") or {}),
        "players": players,
        "ownership": ownership,
        "standings": standings,
        "vip_lineups": vip_lineups,
        "train_clusters": train_clusters,
        "truncation": dict(raw.get("truncation") or {}),
        "metadata": dict(raw.get("metadata") or {}),
        **_carried_live_cut(raw),
    }


def collect_snapshot(
    *,
    sport: str,
    contest_id: int | None = None,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    sources: SnapshotSources | None = None,
    live_golf: LiveGolfSource | None = None,
) -> CollectedSnapshot:
    """Collect one contest's normalized bundle from ``sources``; None builds today's production sources.

    ``live_golf`` is the source those production sources share across one build; ``sources`` carries its own.
    """
    with ExitStack() as stack:
        if sources is None:
            sources = stack.enter_context(production_sources(live_golf=live_golf))
        raw = _collect_from_sources(
            sport=sport, contest_id=contest_id, standings_limit=standings_limit, sources=sources
        )

    standings = list(raw.get("standings") or [])
    bundle_sport = str(raw.get("sport") or sport)
    players, unique_name_to_player_key = _normalize_players(list(raw.get("players") or []), bundle_sport)
    vip_lineups = _normalize_vip_lineup_rows(
        list(raw.get("vip_lineups") or []),
        standings,
        bundle_sport,
        unique_name_to_player_key,
    )
    unique_name_to_player_key = _merge_unique_name_to_player_keys(
        unique_name_to_player_key,
        _build_unique_name_to_player_key_from_vip_lineups(vip_lineups),
    )
    train_clusters = [cluster for cluster in list(raw.get("train_clusters") or []) if isinstance(cluster, dict)]
    ownership = _normalize_ownership_top_lists(dict(raw.get("ownership") or {}), unique_name_to_player_key)

    return CollectedSnapshot(
        bundle=_build_collected_bundle(
            raw,
            standings=standings,
            players=players,
            ownership=ownership,
            vip_lineups=vip_lineups,
            train_clusters=train_clusters,
        )
    )


def collect_raw_bundle(
    *,
    sport: str,
    contest_id: int | None = None,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
) -> dict[str, Any]:
    """Compatibility wrapper returning the normalized bundle mapping."""

    return collect_snapshot(sport=sport, contest_id=contest_id, standings_limit=standings_limit).as_dict()
