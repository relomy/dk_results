"""Pure standings parser: salary rows + standings rows → ContestStandings."""

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from dfs_common.sheets import NumberFormat

from dk_results.domain.game_status import classify_game_status

from .dfs_sheet_domain import CellFormat
from .lineup import Lineup, LockedSlot, SlotPlayer, normalize_name, parse_lineup_string
from .player import Player
from .points import base_points
from .slot_listings import CAPTAIN_SLOT, SlotListings
from .sport import Sport
from .user import User


def _vip_name_key(name: str) -> str:
    """Match configured VIP names to DraftKings standings names case-insensitively."""
    return name.strip().lower()


@dataclass(frozen=True)
class ContestStandings:
    players: dict[str, Player]
    users: list[User]
    vip_list: list[User]
    positions_paid: int | None
    min_rank: int
    min_cash_pts: float
    non_cashing_users: int
    non_cashing_avg_pmr: float
    non_cashing_players: dict[str, int]
    slot_listings: SlotListings = field(default_factory=SlotListings)


def _coerce_positions_paid_str(value: str) -> int | None:
    value = value.strip()
    if not value:
        return None
    try:
        return int(value)
    except ValueError:
        pass
    try:
        float_value = float(value)
    except ValueError:
        return None
    return int(float_value) if float_value.is_integer() else None


def _coerce_positions_paid(positions_paid: Any) -> int | None:
    if positions_paid is None:
        return None
    if isinstance(positions_paid, bool):
        return int(positions_paid)
    if isinstance(positions_paid, int):
        return positions_paid
    if isinstance(positions_paid, float):
        return int(positions_paid) if positions_paid.is_integer() else None
    if isinstance(positions_paid, str):
        return _coerce_positions_paid_str(positions_paid)
    return None


_SALARY_REQUIRED_COLUMNS = {
    "position": ("position",),
    "name": ("name",),
    "roster position": ("roster position", "roster pos"),
    "salary": ("salary",),
    "game info": ("game info",),
    "team": ("teamabbrev", "team"),
}


@dataclass(frozen=True)
class _SalaryColumnIndexes:
    position: int
    name: int
    roster_position: int
    salary: int
    game_info: int
    team: int
    draftable_id: int | None = None

    @property
    def max_index(self) -> int:
        return max(self.position, self.name, self.roster_position, self.salary, self.game_info, self.team)


def _resolve_salary_column_indexes(header: list[str]) -> _SalaryColumnIndexes:
    header_indexes = {str(column).removeprefix("\ufeff").strip().lower(): index for index, column in enumerate(header)}
    missing_columns = [
        label
        for label, aliases in _SALARY_REQUIRED_COLUMNS.items()
        if not any(alias in header_indexes for alias in aliases)
    ]
    if missing_columns:
        raise ValueError(f"Salary CSV is missing required columns: {', '.join(missing_columns)}")

    def index_for(*aliases: str) -> int:
        return next(header_indexes[alias] for alias in aliases if alias in header_indexes)

    return _SalaryColumnIndexes(
        position=index_for("position"),
        name=index_for("name"),
        roster_position=index_for("roster position", "roster pos"),
        salary=index_for("salary"),
        game_info=index_for("game info"),
        team=index_for("teamabbrev", "team"),
        draftable_id=header_indexes.get("id"),
    )


def _draftable_id_from_row(row: list[str], indexes: _SalaryColumnIndexes) -> str | None:
    if indexes.draftable_id is None or indexes.draftable_id >= len(row):
        return None
    return str(row[indexes.draftable_id]).strip() or None


def _parse_salary_row(row: list[str], row_number: int, indexes: _SalaryColumnIndexes) -> tuple[str, Player] | None:
    if not row or all(not str(value).strip() for value in row):
        return None
    if len(row) <= indexes.max_index:
        raise ValueError(
            f"Salary CSV row {row_number} has {len(row)} columns; expected at least {indexes.max_index + 1}"
        )

    pos = row[indexes.position]
    name = normalize_name(row[indexes.name])
    roster_pos = row[indexes.roster_position]
    salary = row[indexes.salary]
    game_info = row[indexes.game_info]
    team_abbv = row[indexes.team]
    draftable_id = _draftable_id_from_row(row, indexes)
    return name, Player(name, pos, roster_pos, salary, game_info, team_abbv, draftable_id=draftable_id)


def _parse_salary_rows(rows: Iterable[list[str]]) -> tuple[dict[str, Player], SlotListings]:
    players: dict[str, Player] = {}
    listings = SlotListings()
    rows_iter = iter(rows)
    header = next(rows_iter, None)
    if not header:
        return players, listings

    indexes = _resolve_salary_column_indexes(header)

    for row_number, row in enumerate(rows_iter, start=2):
        parsed = _parse_salary_row(row, row_number, indexes)
        if parsed is None:
            continue
        name, player = parsed
        players[name] = player
        listings.add(player)
    return players, listings


def _extract_player_stats(row: list[str]) -> tuple[str, str, float, float] | None:
    if len(row) < 10:
        return None
    raw_name = str(row[7]).strip()
    raw_pos = str(row[8]).strip() if len(row) > 8 else ""
    raw_ownership = str(row[9]).strip() if len(row) > 9 else ""
    raw_fpts = str(row[10]).strip() if len(row) > 10 else ""
    if not raw_name or not raw_ownership:
        return None
    try:
        ownership_pct = float(raw_ownership.replace("%", ""))
    except (TypeError, ValueError):
        return None
    fpts = 0.0
    if raw_fpts:
        try:
            fpts = float(raw_fpts)
        except (TypeError, ValueError):
            fpts = 0.0
    return normalize_name(raw_name), raw_pos, ownership_pct, fpts


@dataclass
class _PlayerAggregate:
    """One player's standings rows folded together.

    ``flex_fpts`` is the best points of the player's non-multiplied rows (FLEX, UTIL or a classic slot);
    ``captain_base_fpts`` is the base points recovered from the Captain row.
    """

    ownership_pct_sum: float = 0.0
    captain_ownership_pct_sum: float = 0.0
    positions: set[str] = field(default_factory=set)
    flex_fpts: float | None = None
    captain_base_fpts: float | None = None
    row_count: int = 0

    @property
    def pool_fpts(self) -> float:
        """Base points: the FLEX/UTIL row when the player has one, else the Captain row's base points."""
        if self.flex_fpts is not None:
            return self.flex_fpts
        return self.captain_base_fpts or 0.0

    def add_row(self, name: str, position: str, ownership_pct: float, fpts: float, multiplier: Decimal) -> None:
        self.ownership_pct_sum += ownership_pct
        if position == CAPTAIN_SLOT:
            self.captain_ownership_pct_sum += ownership_pct
        if position:
            self.positions.add(position)
        if multiplier == 1:
            self.flex_fpts = _best(self.flex_fpts, fpts)
        else:
            self.captain_base_fpts = _best(self.captain_base_fpts, base_points(fpts, multiplier, player=name))
        self.row_count += 1


def _best(previous: float | None, value: float) -> float:
    return value if previous is None else max(previous, value)


def _accumulate_player_stats(
    sport: Sport | type[Sport],
    row: list[str],
    aggregated: dict[str, _PlayerAggregate],
) -> None:
    stats = _extract_player_stats(row)
    if not stats:
        return
    name, position, ownership_pct, fpts = stats
    aggregated.setdefault(name, _PlayerAggregate()).add_row(
        name, position, ownership_pct, fpts, sport.slot_multiplier(position)
    )


def _merge_positions(sport: Sport | type[Sport], positions: set[str], fallback: str) -> str:
    if not positions:
        return fallback
    ordered_positions = tuple(dict.fromkeys(sport.positions))
    order_map = {pos: idx for idx, pos in enumerate(ordered_positions)}
    merged = sorted(positions, key=lambda pos: (order_map.get(pos, len(order_map)), pos))
    return "/".join(merged)


def _apply_aggregated_player_stats(
    sport: Sport | type[Sport],
    players: dict[str, Player],
    aggregated: dict[str, _PlayerAggregate],
    logger: logging.Logger,
) -> None:
    for name, stats in aggregated.items():
        player = players.get(name)
        if player is None:
            logger.error("Player %s not found in players[] dict", name)
            continue
        ownership_pct_sum = stats.ownership_pct_sum
        merged_position = _merge_positions(sport, set(stats.positions), player.pos)
        player.standings_pos = merged_position
        player.ownership = ownership_pct_sum / 100
        player.fpts = stats.pool_fpts
        if player.fpts > 0:
            player.value = player.fpts / (player.salary / 1000)
        else:
            player.value = 0
        player.matchup_info = player.get_matchup_info()
        if ownership_pct_sum > 100:
            logger.warning(
                "Ownership exceeds 100%% for %s: %.2f%% across %d rows (positions: %s)",
                name,
                ownership_pct_sum,
                stats.row_count,
                merged_position,
            )


def _apply_captain_ownership(players: dict[str, Player], aggregated: dict[str, _PlayerAggregate]) -> None:
    """Every pool player's Captain share, 0 for one with no Captain row. Left unset until standings carry ownership."""
    if not aggregated:
        return
    for name, player in players.items():
        stats = aggregated.get(name)
        player.captain_ownership = stats.captain_ownership_pct_sum / 100 if stats else 0.0


def _add_to_dict(player: SlotPlayer, d: dict[str, int]) -> dict[str, int]:
    d[player.name] = d.get(player.name, 0) + 1
    return d


def _parse_standing_user(
    sport: Sport | type[Sport], players: dict[str, Player], slot_listings: SlotListings, row: list[str]
) -> tuple[User, int | None, float | None]:
    rank, player_id, name, pmr, points, lineup = row[:6]
    parsed_rank: int | None = None
    parsed_points: float | None = None
    if rank:
        try:
            parsed_rank = int(rank)
        except (TypeError, ValueError):
            pass
    if points:
        try:
            parsed_points = float(points)
        except (TypeError, ValueError):
            pass
    lineupobj = Lineup(sport, players, lineup, slot_listings)
    user = User(parsed_rank, player_id, name, pmr, parsed_points, lineup)
    user.set_lineup_obj(lineupobj)
    return user, parsed_rank, parsed_points


# Sports whose non-cashing entries get a per-player tally of unfinished players.
NON_CASHING_TALLY_SPORTS = ("NFL", "NFLShowdown", "NFLAfternoon", "NFLEarly", "CFB", "NBA", "NBAShowdown", "MLB")


def _record_non_cashing_user(
    sport: Sport | type[Sport],
    players: dict[str, Player],
    slot_listings: SlotListings,
    lineup: str,
    non_cashing_players: dict[str, int],
    showdown_captains: dict[str, int],
) -> None:
    if sport.name not in NON_CASHING_TALLY_SPORTS:
        return
    for player in parse_lineup_string(sport, players, lineup, slot_listings):
        if isinstance(player, LockedSlot):
            continue
        if player.pos == "CPT":
            _add_to_dict(player, showdown_captains)
        if classify_game_status(player.game_info).remaining is not False:
            _add_to_dict(player, non_cashing_players)


def _update_cash_stats(
    positions_paid: int | None,
    parsed_rank: int | None,
    parsed_points: float | None,
    pmr: str,
    sport: Sport | type[Sport],
    players: dict[str, Player],
    slot_listings: SlotListings,
    lineup: str,
    non_cashing_players: dict[str, int],
    showdown_captains: dict[str, int],
    min_rank: int,
    min_cash_pts: float,
    non_cashing_total_pmr: float,
) -> tuple[int, float, float, int]:
    if positions_paid is None or parsed_rank is None or parsed_points is None:
        return min_rank, min_cash_pts, non_cashing_total_pmr, 0
    if parsed_rank <= positions_paid:
        # Cashing is positional: ties and out-of-score-order rows inside the paid
        # positions still cash. The cash line is the last paid position's score.
        if parsed_rank >= min_rank:
            return parsed_rank, parsed_points, non_cashing_total_pmr, 0
        return min_rank, min_cash_pts, non_cashing_total_pmr, 0
    _record_non_cashing_user(sport, players, slot_listings, lineup, non_cashing_players, showdown_captains)
    return min_rank, min_cash_pts, non_cashing_total_pmr + float(pmr), 1


@dataclass
class _StandingsAccumulator:
    sport: Sport | type[Sport]
    players: dict[str, Player]
    slot_listings: SlotListings
    vips: list[str]
    positions_paid: int | None
    users: list[User] = field(default_factory=list)
    vip_list: list[User] = field(default_factory=list)
    min_rank: int = 0
    min_cash_pts: float = 1000.0
    non_cashing_players: dict[str, int] = field(default_factory=dict)
    non_cashing_users: int = 0
    non_cashing_total_pmr: float = 0.0
    showdown_captains: dict[str, int] = field(default_factory=dict)
    aggregated_player_stats: dict[str, _PlayerAggregate] = field(default_factory=dict)
    _vip_keys: set[str] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self._vip_keys = {_vip_name_key(name) for name in self.vips if _vip_name_key(name)}

    def process_row(self, row: list[str]) -> None:
        if not row or len(row) < 6:
            return
        if all(str(col).strip() == "" for col in row[:6]):
            _accumulate_player_stats(self.sport, row, self.aggregated_player_stats)
            return

        user, parsed_rank, parsed_points = _parse_standing_user(self.sport, self.players, self.slot_listings, row)
        self.users.append(user)
        if _vip_name_key(user.name) in self._vip_keys:
            self.vip_list.append(user)

        self.min_rank, self.min_cash_pts, self.non_cashing_total_pmr, added_non_cashing = _update_cash_stats(
            self.positions_paid,
            parsed_rank,
            parsed_points,
            row[3],
            self.sport,
            self.players,
            self.slot_listings,
            row[5],
            self.non_cashing_players,
            self.showdown_captains,
            self.min_rank,
            self.min_cash_pts,
            self.non_cashing_total_pmr,
        )
        self.non_cashing_users += added_non_cashing

        _accumulate_player_stats(self.sport, row, self.aggregated_player_stats)


def _log_top_showdown_captains(
    sport: Sport | type[Sport],
    users: list[User],
    showdown_captains: dict[str, int],
    logger: logging.Logger,
) -> None:
    if sport.name != "NFLShowdown":
        return
    sorted_captains = dict(sorted(showdown_captains.items(), key=lambda item: item[1], reverse=True))
    top_ten_cpts = list(sorted_captains)[:10]
    num_users = len(users)
    summary = "; ".join(
        f"{cpt}={showdown_captains[cpt] / num_users * 100:0.2f}% [{showdown_captains[cpt]}/{num_users}]"
        for cpt in top_ten_cpts
    )
    logger.info("top_captains %s", summary)


def _parse_standings_rows(
    sport: Sport | type[Sport],
    players: dict[str, Player],
    slot_listings: SlotListings,
    standings: Iterable[list[str]],
    positions_paid: int | None,
    vips: list[str],
    logger: logging.Logger,
) -> tuple[list[User], list[User], int, float, int, float, dict[str, int]]:
    standings_iter = iter(standings)
    next(standings_iter, None)

    acc = _StandingsAccumulator(
        sport=sport, players=players, slot_listings=slot_listings, vips=vips, positions_paid=positions_paid
    )
    for row in standings_iter:
        acc.process_row(row)

    _apply_aggregated_player_stats(sport, players, acc.aggregated_player_stats, logger)
    if slot_listings.has_captain_slot:
        _apply_captain_ownership(players, acc.aggregated_player_stats)

    non_cashing_avg_pmr = 0.0
    if acc.non_cashing_users > 0 and acc.non_cashing_total_pmr > 0:
        non_cashing_avg_pmr = acc.non_cashing_total_pmr / acc.non_cashing_users

    logger.debug(
        "non_cashing users=%d total_pmr=%.2f avg_pmr=%.2f",
        acc.non_cashing_users,
        acc.non_cashing_total_pmr,
        non_cashing_avg_pmr,
    )

    _log_top_showdown_captains(sport, acc.users, acc.showdown_captains, logger)

    return (
        acc.users,
        acc.vip_list,
        acc.min_rank,
        acc.min_cash_pts,
        acc.non_cashing_users,
        non_cashing_avg_pmr,
        acc.non_cashing_players,
    )


def parse_contest_standings(
    sport: Sport | type[Sport],
    salary_rows: Iterable[list[str]],
    standings_rows: Iterable[list[str]],
    positions_paid: Any = None,
    vips: list[str] | None = None,
    logger: logging.Logger | None = None,
) -> ContestStandings:
    """Parse salary and standings CSV rows into a ContestStandings."""
    log = logger or logging.getLogger(__name__)
    coerced_positions_paid = _coerce_positions_paid(positions_paid)
    vip_names = list(vips) if vips else []

    players, slot_listings = _parse_salary_rows(salary_rows)

    (
        users,
        vip_list,
        min_rank,
        min_cash_pts,
        non_cashing_users,
        non_cashing_avg_pmr,
        non_cashing_players,
    ) = _parse_standings_rows(sport, players, slot_listings, standings_rows, coerced_positions_paid, vip_names, log)

    for vip in vip_list:
        vip.set_lineup(parse_lineup_string(sport, players, vip.lineup_str, slot_listings))

    return ContestStandings(
        players=players,
        users=users,
        vip_list=vip_list,
        positions_paid=coerced_positions_paid,
        min_rank=min_rank,
        min_cash_pts=min_cash_pts,
        non_cashing_users=non_cashing_users,
        non_cashing_avg_pmr=non_cashing_avg_pmr,
        non_cashing_players=non_cashing_players,
        slot_listings=slot_listings,
    )


def _is_pga_like(sport_name: str) -> bool:
    return sport_name in ("PGA", "GOLF") or "PGA" in sport_name


# Column offsets within a `Player.writeable` row, relative to the row's own
# start. PGA/GOLF write a shorter row than other sports and have no Value
# column at all: [pos, name, salary, own, fpts] vs.
# [pos, name, team, matchup, salary, own, fpts, value].
def _standings_salary_col(sport_name: str) -> int:
    return 2 if _is_pga_like(sport_name) else 4


def _standings_own_col(sport_name: str) -> int:
    return 3 if _is_pga_like(sport_name) else 5


def _standings_pts_col(sport_name: str) -> int:
    return 4 if _is_pga_like(sport_name) else 6


def players_to_values(players: dict[str, Player], sport_name: str) -> tuple[list[list], list[CellFormat]]:
    """Return sheet-ready rows (sorted by ownership, zero-ownership filtered) and their format plan."""
    sorted_players = sorted(players, key=lambda x: players[x].ownership, reverse=True)
    values = [players[p].writeable(sport_name) for p in sorted_players if players[p].ownership > 0]
    own_col = _standings_own_col(sport_name)
    salary_col = _standings_salary_col(sport_name)
    pts_col = _standings_pts_col(sport_name)
    pga_like = _is_pga_like(sport_name)
    format_plan = []
    for row in range(len(values)):
        format_plan.append(CellFormat(row=row, col=own_col, number_format=NumberFormat.PERCENT))
        format_plan.append(CellFormat(row=row, col=salary_col, number_format=NumberFormat.CURRENCY))
        format_plan.append(CellFormat(row=row, col=pts_col, number_format=NumberFormat.DECIMAL(1)))
        if not pga_like:
            format_plan.append(CellFormat(row=row, col=pts_col + 1, number_format=NumberFormat.DECIMAL(1)))
    return values, format_plan
