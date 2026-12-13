"""Sheet factory that tolerates sports with no Google Sheet tab.

A sport whose ``sheet_name`` is ``None`` (for example NBAShowdown) has no tab.
``SportProcessor`` still runs it so the snapshot can select its live contest;
``NoSheet`` absorbs the sheet writes instead of failing on a missing tab.
"""

import datetime
from typing import Any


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

    def write_vip_lineups(self, lineups: list[dict[str, Any]], /) -> bool:
        """Write nothing; ``False`` tells the caller no tab received the lineups."""
        return False

    def add_non_cashing_info(self, info: list[list[Any]], /) -> None:
        return None

    def add_train_info(self, info: list[list[Any]], /) -> None:
        return None

    def add_optimal_lineup(self, info: list[list[Any]], /) -> None:
        return None
