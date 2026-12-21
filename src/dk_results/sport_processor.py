from __future__ import annotations

import datetime
import logging
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from dk_results.analytics.trainfinder import TrainFinder
from dk_results.contest_fetch import FetchedContest
from dk_results.domain.contest_standings import ContestStandings, players_to_values
from dk_results.domain.sport import Sport
from dk_results.notifications.bonus_announcements import announce_vip_bonuses
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow, VipCashStatus

logger = logging.getLogger(__name__)


def _make_optimizer(*args: Any, **kwargs: Any) -> Any:
    """Build the lineup optimizer, importing it on demand; it pulls in pulp and numpy."""
    from dk_results.analytics.optimizer import Optimizer

    return Optimizer(*args, **kwargs)


# ── Ports ──────────────────────────────────────────────────────────────────────


@runtime_checkable
class SheetPort(Protocol):
    def clear_standings(self) -> None: ...
    def clear_lineups(self) -> None: ...
    def write_players(self, values: Any, format_plan: Any = ()) -> None: ...
    def add_contest_details(self, contest_name: str, positions_paid: int | None) -> None: ...
    def add_last_updated(self, dt: datetime.datetime, /) -> None: ...
    def add_min_cash(self, pts: float, /) -> None: ...
    def write_vip_lineups(self, lineups: list[dict[str, Any]], /) -> bool: ...
    def add_non_cashing_info(self, info: list[list[Any]], /) -> None: ...
    def add_train_info(self, info: list[list[Any]], /) -> None: ...
    def add_optimal_lineup(self, info: list[list[Any]], /) -> None: ...


@runtime_checkable
class BonusSenderPort(Protocol):
    def send_message(self, message: str) -> None: ...


# ── Config ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class SportProcessorConfig:
    """Writer limits. ``fetch_contest`` owns the salary, standings and cookie files."""

    salary_limit: int = 40_000
    write_optimal_lineup: bool = True


# ── Module ─────────────────────────────────────────────────────────────────────

# The sheet line's reason for a contest without VIP lineups is the fetch's, except with no VIPs at all.
_NO_LINEUPS_SHEET_REASON = {"empty_vip_set": "empty_vip_lineups"}


def _format_train_clusters(clusters: Iterable[Any]) -> str:
    return ",".join(f"{c.user_count}:{c.points}:{c.pmr}" for c in clusters)


def _format_player_events(selected_players: Iterable[Any]) -> str:
    return "; ".join(f"{s.player.name} ({s.player.game_info})" for s in selected_players)


class SportProcessor:
    """
    The writer: ``write`` puts one fetched contest into the outputs that follow a live poll.

    The outputs are the sheet, the persisted cash status (ADR-0011) and the bonus announcements.
    Each is isolated: one that fails is logged as ``<output>_write failed sport=...`` with its
    traceback and the others still run. ``write`` never raises an ``Exception`` subclass, so a
    bad output cannot stop its sport from being published.

    Construction-time dependencies are injected; ``optimizer_factory`` defaults to a lazy import of
    the solver, so a run with no live lineup solve never loads it. One instance may be reused across sports.
    Not idempotent: sheet writes are destructive (clear then write).
    """

    def __init__(
        self,
        *,
        contest_db: ContestDatabase,
        sheet_factory: Callable[[str], SheetPort],
        bonus_sender: BonusSenderPort | None,
        config: SportProcessorConfig,
        now: datetime.datetime,
        vips: list[str],
        optimizer_factory: Callable[..., Any] = _make_optimizer,
    ) -> None:
        self._optimizer_factory = optimizer_factory
        self._db = contest_db
        self._sheet_factory = sheet_factory
        self._bonus_sender = bonus_sender
        self._config = config
        self._now = now
        self._vips = vips

    def write(self, fetched: FetchedContest) -> None:
        """Write the sheet, persist the cash status and announce the bonuses for one fetched contest."""
        for output, step in (
            ("cash_status", self._persist_cash_status),
            ("sheet", self._write_sheet),
            ("bonuses", self._announce_vip_bonuses),
        ):
            try:
                step(fetched)
            except Exception:
                logger.exception("%s_write failed sport=%s", output, fetched.sport.name)

    # ── Outputs ────────────────────────────────────────────────────────────────

    def _write_sheet(self, fetched: FetchedContest) -> None:
        sport = fetched.sport
        sheet = self._sheet_factory(sport.name)
        results = fetched.standings
        self._maybe_write_optimal_lineup(sheet=sheet, results=results, sport_cls=sport, sport_name=sport.name)
        self._write_standings(sheet, results, sport.name, fetched.contest)
        self._write_vip_lineups(sheet, fetched, sport.name)
        self._write_non_cashing_info(sheet, results)
        self._write_train_info(sheet, results)

    def _persist_cash_status(self, fetched: FetchedContest) -> None:
        """
        Persist this poll's cash line and VIP cash-status rows (ADR-0011).

        ``min_rank`` is 0 until a cashing user is found, so that sentinel (rather
        than a real rank of 0) is what means "no cash line yet" here. Until the
        cash line is known, VIP statuses are cleared rather than persisted: a
        VIP rank means nothing to render without a cash line to compare it
        against (spec #138), so `!live` must see no rows and skip its bullets.
        """
        results = fetched.standings
        cash_line_rank = results.min_rank or None
        cash_line_points = results.min_cash_pts if cash_line_rank is not None else None
        statuses = (
            [VipCashStatus(vip_name=vip.name, rank=vip.rank, points=vip.pts) for vip in results.vip_list]
            if cash_line_rank is not None
            else []
        )
        self._db.persist_standings_cash_snapshot(int(fetched.contest.dk_id), cash_line_rank, cash_line_points, statuses)

    def _announce_vip_bonuses(self, fetched: FetchedContest) -> None:
        if not self._bonus_sender or not fetched.vip_lineups:
            return
        announce_vip_bonuses(
            conn=self._db.conn,
            sport=fetched.sport.name,
            contest_id=int(fetched.contest.dk_id),
            vip_lineups=[lineup.to_dict() for lineup in fetched.vip_lineups],
            sender=self._bonus_sender,
            now=self._now,
            logger=logger,
        )

    # ── Sheet steps ────────────────────────────────────────────────────────────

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

            optimizer = self._optimizer_factory(sport_cls, results.players, slot_listings=results.slot_listings)
            optimized_players = optimizer.get_optimal_lineup()
            if optimized_players:
                optimized_players.sort(key=lambda sp: (sport_cls.positions.index(sp.slot), sp.player.name))
            if not optimized_players:
                return

            optimized_info: list[list[Any]] = [["Pos", "Name", "Salary", "Pts", "Value", "Own%"]]
            for selected in optimized_players:
                player = selected.player
                row = [selected.slot, player.name, selected.salary, selected.points, selected.value, player.ownership]
                logger.debug(
                    "top_player sport=%s pos=%s name=%r score=%s salary=%s value=%.2f own=%s",
                    sport_name,
                    selected.slot,
                    player.name,
                    selected.points,
                    selected.salary,
                    selected.value,
                    player.ownership,
                )
                optimized_info.append(row)
            logger.debug("top_player_detail sport=%s events=%s", sport_name, _format_player_events(optimized_players))
            sheet.add_optimal_lineup(optimized_info)
        except Exception:
            logger.exception("Error in optimal lineup: sport=%s", sport_name)

    def _write_standings(
        self, sheet: SheetPort, results: ContestStandings, sport_name: str, contest: ContestRow
    ) -> None:
        sheet.clear_standings()
        values, format_plan = players_to_values(results.players, sport_name)
        sheet.write_players(values, format_plan)
        sheet.add_contest_details(contest.name, contest.positions_paid)
        logger.info("sheet_write_players sport=%s", sport_name)
        sheet.add_last_updated(self._now)
        if results.min_cash_pts > 0:
            logger.info("min_cash_pts sport=%s pts=%d", sport_name, results.min_cash_pts)
            sheet.add_min_cash(results.min_cash_pts)

    def _write_vip_lineups(self, sheet: SheetPort, fetched: FetchedContest, sport_name: str) -> None:
        dk_id = int(fetched.contest.dk_id)
        self._log_vip_detection(
            sport=sport_name,
            contest_id=dk_id,
            requested=len(self._vips),
            found=len(fetched.standings.vip_list),
            attempted=True,
            reason="empty_vip_set" if not self._vips else "not_applicable",
        )
        lineups = [lineup.to_dict() for lineup in fetched.vip_lineups]
        if not lineups:
            reason = fetched.vip_fetch_reason
            self._log_vip_sheet_write(
                sport=sport_name,
                contest_id=dk_id,
                lineups=0,
                written=False,
                elapsed_ms=0,
                reason=_NO_LINEUPS_SHEET_REASON.get(reason, reason),
            )
            return
        started = time.perf_counter()
        sheet.clear_lineups()
        written = sheet.write_vip_lineups(lineups)
        self._log_vip_sheet_write(
            sport=sport_name,
            contest_id=dk_id,
            lineups=len(lineups),
            written=written,
            elapsed_ms=int((time.perf_counter() - started) * 1000),
            reason="not_applicable" if written else "no_sheet",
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
