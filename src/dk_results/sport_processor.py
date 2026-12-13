from __future__ import annotations

import csv
import datetime
import logging
import os
import sqlite3
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

import requests
from dfs_common import state

from dk_results.analytics.optimizer import Optimizer
from dk_results.analytics.trainfinder import TrainFinder
from dk_results.domain.contest_standings import ContestStandings, parse_contest_standings, players_to_values
from dk_results.domain.sport import Sport
from dk_results.notifications.bonus_announcements import announce_vip_bonuses
from dk_results.persistence.contestdatabase import ContestDatabase, VipCashStatus
from dk_results.vip_lineups import build_vip_entries, fetch_vip_lineups

logger = logging.getLogger(__name__)


# ── Ports ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class DkPort(Protocol):
    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None: ...
    def download_contest_rows(
        self,
        contest_id: int,
        *,
        timeout: int = 30,
        cookies_dump_file: str | None = None,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None: ...
    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]: ...
    def get_entry(
        self,
        draft_group: int,
        entry_key: str,
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]: ...
    def clone_auth_to(self, target_session: requests.Session) -> None: ...


@runtime_checkable
class SheetPort(Protocol):
    def clear_standings(self) -> None: ...
    def clear_lineups(self) -> None: ...
    def write_players(self, values: Any, format_plan: Any = ()) -> None: ...
    def add_contest_details(self, contest_name: str, positions_paid: int | None) -> None: ...
    def add_last_updated(self, dt: datetime.datetime, /) -> None: ...
    def add_min_cash(self, pts: float, /) -> None: ...
    def write_vip_lineups(self, lineups: list[dict[str, Any]], /) -> None: ...
    def add_non_cashing_info(self, info: list[list[Any]], /) -> None: ...
    def add_train_info(self, info: list[list[Any]], /) -> None: ...
    def add_optimal_lineup(self, info: list[list[Any]], /) -> None: ...


@runtime_checkable
class BonusSenderPort(Protocol):
    def send_message(self, message: str) -> None: ...


# ── Config ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SportProcessorConfig:
    salary_dir: str
    contest_dir: str
    cookies_file: str
    salary_limit: int = 40_000
    write_optimal_lineup: bool = True


# ── Exceptions ─────────────────────────────────────────────────────────────────


class NoLiveContestError(Exception):
    pass


class StandingsUnavailableError(Exception):
    pass


class StandsParseError(Exception):
    pass


# ── Module ─────────────────────────────────────────────────────────────────────


def _format_train_clusters(clusters: Iterable[Any]) -> str:
    return ",".join(f"{c.user_count}:{c.points}:{c.pmr}" for c in clusters)


def _format_player_events(selected_players: Iterable[Any]) -> str:
    return "; ".join(f"{s.player.name} ({s.player.game_info})" for s in selected_players)


class SportProcessor:
    """
    Coordinates the full "process one sport → write sheet" workflow.

    Construction-time dependencies are injected; nothing is constructed inline.
    One instance may be reused across sports in a run.

    Ordering guarantee (enforced internally):
      1. DB lookup → NoLiveContestError if no contest
      2. Salary CSV download
      3. Contest standings download → StandingsUnavailableError if empty
      4. Parse standings → StandsParseError on failure
      5. Sheet writes (clear → players → VIP lineups → non-cashing → train)
      6. Bonus announcements (after VIP lineups written)

    Not idempotent: sheet writes are destructive (clear then write).
    """

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        dk: DkPort,
        sheet_factory: Callable[[str], SheetPort],
        bonus_sender: BonusSenderPort | None,
        config: SportProcessorConfig,
        now: datetime.datetime,
        vips: list[str],
    ) -> None:
        self._db = contest_db
        self._dk = dk
        self._sheet_factory = sheet_factory
        self._bonus_sender = bonus_sender
        self._config = config
        self._now = now
        self._vips = vips

    def run(self, sport_name: str, sport_cls: type[Sport]) -> int:
        """
        Process one sport end-to-end: DB lookup → download → parse → sheet write.

        Returns the DraftKings contest_id on success.
        Raises NoLiveContestError, StandingsUnavailableError, or StandsParseError
        when the sport must be skipped; callers should catch and continue.
        """
        result = self._db.get_live_contest(sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword)
        if not result:
            raise NoLiveContestError(sport_name)

        dk_id, name, draft_group, positions_paid, _start_date = result
        fn = os.path.join(self._config.salary_dir, f"DKSalaries_{sport_name}_{self._now:%A}.csv")

        if draft_group:
            logger.info("salary_download draft_group=%d", draft_group)
            self._dk.download_salary_csv(sport_name, draft_group, fn)

        contest_list = self._dk.download_contest_rows(
            dk_id,
            timeout=30,
            cookies_dump_file=self._config.cookies_file,
            contest_dir=self._config.contest_dir,
        )
        if not contest_list:
            logger.warning("Contest standings download failed or was empty for dk_id=%s; skipping.", dk_id)
            raise StandingsUnavailableError(sport_name)

        sheet = self._sheet_factory(sport_name)

        try:
            results = self._build_results(
                sport_cls=sport_cls,
                contest_id=int(dk_id),
                salary_csv=fn,
                positions_paid=positions_paid,
                standings_rows=contest_list,
            )
        except Exception as err:
            logger.exception("Failed to parse contest standings: sport=%s contest_id=%s", sport_name, dk_id)
            raise StandsParseError(sport_name) from err

        self._persist_cash_status(int(dk_id), results)
        self._maybe_write_optimal_lineup(sheet=sheet, results=results, sport_cls=sport_cls, sport_name=sport_name)
        self._write_standings(sheet, results, sport_name, int(dk_id), name, positions_paid)
        self._write_vip_lineups(
            sheet, results, sport_name, int(dk_id), draft_group, has_sheet=sport_cls.sheet_name is not None
        )
        self._write_non_cashing_info(sheet, results)
        self._write_train_info(sheet, results)

        return int(dk_id)

    # ── Private workflow steps ─────────────────────────────────────────────────

    def _build_results(
        self,
        *,
        sport_cls: type[Sport],
        contest_id: int,
        salary_csv: str,
        positions_paid: int | None,
        standings_rows: list[list[str]],
    ) -> ContestStandings:
        logger.debug("standings_parse sport=%s contest_id=%s", sport_cls.name, contest_id)
        with open(salary_csv, encoding="utf-8-sig", newline="") as fp:
            salary_rows = list(csv.reader(fp, delimiter=","))
        return parse_contest_standings(
            sport_cls,
            salary_rows,
            standings_rows,
            positions_paid=positions_paid,
            vips=self._vips,
        )

    def _persist_cash_status(self, dk_id: int, results: ContestStandings) -> None:
        """
        Persist this poll's cash line and VIP cash-status rows (ADR-0011).

        ``min_rank`` is 0 until a cashing user is found, so that sentinel (rather
        than a real rank of 0) is what means "no cash line yet" here. Until the
        cash line is known, VIP statuses are cleared rather than persisted: a
        VIP rank means nothing to render without a cash line to compare it
        against (spec #138), so `!live` must see no rows and skip its bullets.
        """
        cash_line_rank = results.min_rank or None
        cash_line_points = results.min_cash_pts if cash_line_rank is not None else None
        statuses = (
            [VipCashStatus(vip_name=vip.name, rank=vip.rank, points=vip.pts) for vip in results.vip_list]
            if cash_line_rank is not None
            else []
        )
        self._db.persist_standings_cash_snapshot(dk_id, cash_line_rank, cash_line_points, statuses)

    def _maybe_write_optimal_lineup(
        self,
        *,
        sheet: SheetPort,
        results: ContestStandings,
        sport_cls: type[Sport],
        sport_name: str,
    ) -> None:
        try:
            if (sport_cls.allow_optimizer is False) or (not self._config.write_optimal_lineup):
                logger.info("Skipping optimal lineup for %s", sport_name)
                return

            optimizer = Optimizer(sport_cls, results.players)
            optimized_players = optimizer.get_optimal_lineup()
            if optimized_players:
                optimized_players.sort(key=lambda sp: (sport_cls.positions.index(sp.slot), sp.player.name))
            if not optimized_players:
                return

            optimized_info: list[list[Any]] = [["Pos", "Name", "Salary", "Pts", "Value", "Own%"]]
            for selected in optimized_players:
                player = selected.player
                row = [selected.slot, player.name, player.salary, player.fpts, player.value, player.ownership]
                logger.info(
                    "top_player sport=%s pos=%s name=%r score=%s salary=%s value=%.2f own=%s",
                    sport_name,
                    selected.slot,
                    player.name,
                    player.fpts,
                    player.salary,
                    float(player.value) if player.value is not None else 0.0,
                    player.ownership,
                )
                optimized_info.append(row)
            logger.debug("top_player_detail sport=%s events=%s", sport_name, _format_player_events(optimized_players))
            sheet.add_optimal_lineup(optimized_info)
        except Exception:
            logger.exception("Error in optimal lineup: sport=%s", sport_name)

    def _write_standings(
        self,
        sheet: SheetPort,
        results: ContestStandings,
        sport_name: str,
        dk_id: int,
        contest_name: str,
        positions_paid: int | None,
    ) -> None:
        sheet.clear_standings()
        values, format_plan = players_to_values(results.players, sport_name)
        sheet.write_players(values, format_plan)
        sheet.add_contest_details(contest_name, positions_paid)
        logger.info("sheet_write_players sport=%s", sport_name)
        sheet.add_last_updated(self._now)
        if results.min_cash_pts > 0:
            logger.info("min_cash_pts sport=%s pts=%d", sport_name, results.min_cash_pts)
            sheet.add_min_cash(results.min_cash_pts)

    def _log_vip_skip(
        self, sport_name: str, dk_id: int, requested_vips: int, fetch_reason: str, sheet_reason: str
    ) -> None:
        self._log_vip_fetch(
            sport=sport_name,
            contest_id=dk_id,
            requested=requested_vips,
            fetched=0,
            missing_roster=requested_vips,
            failures=0,
            attempted=False,
            reason=fetch_reason,
        )
        self._log_vip_sheet_write(
            sport=sport_name,
            contest_id=dk_id,
            lineups=0,
            written=False,
            elapsed_ms=0,
            reason=sheet_reason,
        )

    def _fetch_vip_lineups_for_sheet(
        self,
        results: ContestStandings,
        sport_name: str,
        dk_id: int,
        draft_group: int,
        requested_vips: int,
    ) -> tuple[list[dict[str, Any]], str]:
        vip_entries = build_vip_entries(results.vip_list)
        fetch_requested = len(vip_entries) if vip_entries else requested_vips
        player_salary_map: dict[str, int] = {n: p.salary for n, p in results.players.items()}
        fetch_failures = 0
        fetch_reason = "not_applicable"
        try:
            raw_lineups = fetch_vip_lineups(
                dk_id,
                draft_group,
                self._dk,
                vips=self._vips,
                vip_entries=vip_entries,
                player_salary_map=player_salary_map,
            )
            vip_lineups = [vl.to_dict() for vl in raw_lineups]
            if not vip_lineups:
                fetch_reason = "empty_vip_lineups"
        except Exception:
            fetch_failures = 1
            fetch_reason = "fetch_error"
            vip_lineups = []
            logger.exception("Failed VIP lineup fetch: sport=%s contest_id=%s", sport_name, dk_id)

        fetched_count = len(vip_lineups)
        self._log_vip_fetch(
            sport=sport_name,
            contest_id=dk_id,
            requested=fetch_requested,
            fetched=fetched_count,
            missing_roster=max(fetch_requested - fetched_count, 0),
            failures=fetch_failures,
            attempted=True,
            reason=fetch_reason,
        )
        return vip_lineups, fetch_reason

    def _announce_vip_bonuses_for_sport(self, sport_name: str, dk_id: int, vip_lineups: list[dict[str, Any]]) -> None:
        if not self._bonus_sender:
            return
        try:
            with sqlite3.connect(str(state.contests_db_path())) as conn:
                announce_vip_bonuses(
                    conn=conn,
                    sport=sport_name,
                    contest_id=dk_id,
                    vip_lineups=vip_lineups,
                    sender=self._bonus_sender,
                    logger=logger,
                )
        except sqlite3.Error:
            logger.exception("Failed bonus announcement DB flow for %s (%s)", sport_name, dk_id)

    def _write_vip_lineups_to_sheet(
        self,
        sheet: SheetPort,
        sport_name: str,
        dk_id: int,
        vip_lineups: list[dict[str, Any]],
        *,
        has_sheet: bool,
    ) -> None:
        started = time.perf_counter()
        sheet.clear_lineups()
        sheet.write_vip_lineups(vip_lineups)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        self._log_vip_sheet_write(
            sport=sport_name,
            contest_id=dk_id,
            lineups=len(vip_lineups),
            written=has_sheet,
            elapsed_ms=elapsed_ms,
            reason="not_applicable" if has_sheet else "no_sheet",
        )
        self._announce_vip_bonuses_for_sport(sport_name, dk_id, vip_lineups)

    def _write_vip_lineups(
        self,
        sheet: SheetPort,
        results: ContestStandings,
        sport_name: str,
        dk_id: int,
        draft_group: int | None,
        *,
        has_sheet: bool,
    ) -> None:
        self._log_vip_detection(
            sport=sport_name,
            contest_id=dk_id,
            requested=len(self._vips),
            found=len(results.vip_list),
            attempted=True,
            reason="empty_vip_set" if not self._vips else "not_applicable",
        )

        requested_vips = len(results.vip_list)

        if not self._vips:
            self._log_vip_skip(sport_name, dk_id, 0, "empty_vip_set", "empty_vip_lineups")
            return

        if draft_group is None:
            logger.warning("No draft group found for sport, cannot pull VIP lineups from API.")
            self._log_vip_skip(sport_name, dk_id, requested_vips, "no_draft_group", "no_draft_group")
            return

        vip_lineups, fetch_reason = self._fetch_vip_lineups_for_sheet(
            results, sport_name, dk_id, draft_group, requested_vips
        )

        if vip_lineups:
            self._write_vip_lineups_to_sheet(sheet, sport_name, dk_id, vip_lineups, has_sheet=has_sheet)
        else:
            self._log_vip_sheet_write(
                sport=sport_name,
                contest_id=dk_id,
                lineups=0,
                written=False,
                elapsed_ms=0,
                reason=fetch_reason,
            )

    def _write_non_cashing_info(self, sheet: SheetPort, results: ContestStandings) -> None:
        if results.non_cashing_users > 0:
            logger.info("Writing non_cashing info")
            info: list[list[Any]] = [
                ["Non-Cashing Info", ""],
                ["Users not cashing", results.non_cashing_users],
                ["Avg PMR Remaining", results.non_cashing_avg_pmr],
            ]
            if results.non_cashing_players:
                info.append(["Top 10 Own% Remaining", ""])
                sorted_non_cashing: dict[str, int] = dict(
                    sorted(results.non_cashing_players.items(), key=lambda item: item[1], reverse=True)
                )
                for p, count in list(sorted_non_cashing.items())[:10]:
                    info.append([p, float(count / results.non_cashing_users)])
            sheet.add_non_cashing_info(info)

    def _write_train_info(self, sheet: SheetPort, results: ContestStandings) -> None:
        if not (results and results.users):
            return
        trainfinder = TrainFinder(results.users)
        total_users = trainfinder.get_total_users()
        users_above_salary = trainfinder.get_total_users_above_salary(self._config.salary_limit)
        logger.info(
            "train_summary total_users=%d salary_limit=%d users_above_salary=%d",
            total_users,
            self._config.salary_limit,
            users_above_salary,
        )
        trains = trainfinder.get_users_above_salary_spent(self._config.salary_limit)
        for key in [k for k in trains if trains[k].user_count == 1]:
            del trains[key]
        sorted_trains = OrderedDict(sorted(trains.items(), key=lambda kv: kv[1].user_count, reverse=True)[:5])
        info: list[list[Any]] = [["Rank", "Users", "Score", "PMR"]]
        logger.debug("train_clusters top=%s", _format_train_clusters(sorted_trains.values()))
        for cluster in sorted_trains.values():
            row = [cluster.rank, cluster.user_count, cluster.points, cluster.pmr]
            if cluster.lineup:
                row.extend([player.name for player in cluster.lineup.lineup])
            info.append(row)
        sheet.add_train_info(info)

    # ── Structured logging ─────────────────────────────────────────────────────

    @staticmethod
    def _format_log_value(value: Any) -> str:
        if isinstance(value, bool):
            return str(value).lower()
        if value is None:
            return "none"
        return str(value)

    @classmethod
    def _format_event_fields(cls, fields: dict[str, Any]) -> str:
        return " ".join(f"{k}={cls._format_log_value(v)}" for k, v in fields.items())

    @classmethod
    def _log_structured_info(cls, event: str, **fields: Any) -> None:
        body = cls._format_event_fields(fields)
        logger.info("%s %s", event, body)

    @classmethod
    def _log_vip_detection(
        cls, *, sport: str, contest_id: int | None, requested: int, found: int, attempted: bool, reason: str
    ) -> None:
        cls._log_structured_info(
            "vip_detection",
            sport=sport,
            contest_id=contest_id,
            requested=requested,
            found=found,
            attempted=attempted,
            reason=reason,
        )

    @classmethod
    def _log_vip_fetch(
        cls,
        *,
        sport: str,
        contest_id: int | None,
        requested: int,
        fetched: int,
        missing_roster: int,
        failures: int,
        attempted: bool,
        reason: str,
    ) -> None:
        cls._log_structured_info(
            "vip_fetch",
            sport=sport,
            contest_id=contest_id,
            requested=requested,
            fetched=fetched,
            missing_roster=missing_roster,
            failures=failures,
            attempted=attempted,
            reason=reason,
        )

    @classmethod
    def _log_vip_sheet_write(
        cls,
        *,
        sport: str,
        contest_id: int | None,
        lineups: int,
        written: bool,
        elapsed_ms: int,
        reason: str,
    ) -> None:
        cls._log_structured_info(
            "vip_sheet_write",
            sport=sport,
            contest_id=contest_id,
            lineups=lineups,
            written=written,
            elapsed_ms=elapsed_ms,
            reason=reason,
        )
