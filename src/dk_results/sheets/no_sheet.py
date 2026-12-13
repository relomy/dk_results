"""Sheet factory that tolerates sports with no Google Sheet tab.

A sport whose ``lineup_range`` is unset (for example NBAShowdown) has no tab.
``SportProcessor`` still runs it so the snapshot can select its live contest;
``NoSheet`` absorbs the sheet writes instead of failing on a missing tab.
"""

import datetime
from typing import Any

from dk_results.domain.sport import get_lineup_range

from .dfs_sheet_service import DfsSheetService
from .sheets_service import build_dfs_sheet_service


class NoSheet:
    """A ``SheetPort`` adapter that writes nothing."""

    def clear_standings(self) -> None:
        return None

    def clear_lineups(self) -> None:
        return None

    def write_players(self, values: Any, format_plan: Any = ()) -> None:
        return None

    def add_contest_details(self, contest_name: str, positions_paid: int | None) -> None:
        return None

    def add_last_updated(self, dt: datetime.datetime, /) -> None:
        return None

    def add_min_cash(self, pts: float, /) -> None:
        return None

    def write_vip_lineups(self, lineups: list[dict[str, Any]], /) -> None:
        return None

    def add_non_cashing_info(self, info: list[list[Any]], /) -> None:
        return None

    def add_train_info(self, info: list[list[Any]], /) -> None:
        return None

    def add_optimal_lineup(self, info: list[list[Any]], /) -> None:
        return None


def sheet_for_sport(sport: str) -> DfsSheetService | NoSheet:
    """Return the sport's sheet service, or ``NoSheet`` when it has no tab."""
    if get_lineup_range(sport) is None:
        return NoSheet()
    return build_dfs_sheet_service(sport)
