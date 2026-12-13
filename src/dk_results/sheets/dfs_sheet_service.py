"""Service layer for DFS sheet operations."""

import datetime
from collections.abc import Sequence
from typing import Any

from dfs_common.sheets import NumberFormat, SheetClient

from dk_results.domain.dfs_sheet_domain import (
    VIP_LINEUP_ROW_WIDTH,
    CellFormat,
    build_values_for_vip_lineup,
    data_range_for_sport,
    header_range_for_sport,
    lineup_range_for_sport,
    parse_range,
)


class DfsSheetService:
    """Sheet operations for DFS lineups and standings."""

    def __init__(self, client: SheetClient, sport: str) -> None:
        self._client = client
        self.sport = sport
        self.data_range = data_range_for_sport(sport)
        self.columns: list[str] | None = None
        self.values: list[list[Any]] | None = None

    def _ensure_loaded(self) -> None:
        if self.columns is None:
            self.columns = self._client.get_values(header_range_for_sport(self.sport))[0]
        if self.values is None:
            self.values = self._client.get_values(self.data_range)

    def _write(self, values: Sequence[Sequence[Any]], cell_range: str) -> None:
        self._client.write_values([list(row) for row in values], cell_range, value_input_option="USER_ENTERED")

    def _write_with_format(
        self,
        values: Sequence[Sequence[Any]],
        cell_range: str,
        formats: Sequence[tuple[str, NumberFormat]],
    ) -> None:
        self._client.write_values_with_format(
            [list(row) for row in values],
            cell_range,
            list(formats),
            value_input_option="USER_ENTERED",
        )

    def find_sheet_id(self, title: str, *, partial: bool = False) -> int | None:
        return self._client.find_sheet_id(title, partial=partial)

    def clear_standings(self) -> None:
        self._client.clear_range(self.data_range)

    def clear_lineups(self) -> None:
        self._client.clear_range(lineup_range_for_sport(self.sport))

    def write_players(self, values: Sequence[Sequence[Any]], format_plan: Sequence[CellFormat] = ()) -> None:
        if not format_plan:
            self._write(values, self.data_range)
            return
        origin = parse_range(self.data_range)
        start_col_index = self._column_letters_to_index(origin.start_col)
        formats: list[tuple[str, NumberFormat]] = [
            (
                (
                    f"{self._column_index_to_letters(start_col_index + cell_format.col)}"
                    f"{origin.start_row + cell_format.row}"
                ),
                cell_format.number_format,
            )
            for cell_format in format_plan
        ]
        end_row = origin.start_row + len(values) - 1
        cell_range = f"{origin.sheet}!{origin.start_col}{origin.start_row}:{origin.end_col}{end_row}"
        self._write_with_format(values, cell_range, formats)

    def write_column(self, column: str, values: Sequence[Sequence[Any]], start_row: int = 2) -> None:
        cell_range = f"{self.sport}!{column}{start_row}:{column}"
        self._write(values, cell_range)

    def write_columns(
        self,
        start_col: str,
        end_col: str,
        values: Sequence[Sequence[Any]],
        start_row: int = 2,
    ) -> None:
        cell_range = f"{self.sport}!{start_col}{start_row}:{end_col}"
        self._write(values, cell_range)

    def add_last_updated(self, dt_updated: datetime.datetime) -> None:
        cell_range = f"{self.sport}!L1:Q1"
        values = [["Last Updated", "", dt_updated.strftime("%Y-%m-%d %H:%M:%S")]]
        self._write(values, cell_range)

    def add_contest_details(self, contest_name: str, positions_paid: int | None) -> None:
        cell_range = f"{self.sport}!X1:Y1"
        values = [[positions_paid, contest_name]]
        self._write(values, cell_range)

    def add_min_cash(self, min_cash: float) -> None:
        cell_range = f"{self.sport}!W1:W1"
        values = [[min_cash]]
        self._write(values, cell_range)

    def add_non_cashing_info(self, non_cashing_info: list[list[Any]]) -> None:
        cell_range = f"{self.sport}!X3:Y16"
        self._write(non_cashing_info, cell_range)

    @staticmethod
    def _column_letters_to_index(column: str) -> int:
        index = 0
        for char in column:
            index = index * 26 + (ord(char) - ord("A") + 1)
        return index

    @staticmethod
    def _column_index_to_letters(index: int) -> str:
        letters = ""
        while index > 0:
            index, remainder = divmod(index - 1, 26)
            letters = chr(ord("A") + remainder) + letters
        return letters

    def add_train_info(self, train_info: list[list[Any]]) -> None:
        start_col = "AA"
        min_columns = 13
        max_columns = max((len(row) for row in train_info), default=min_columns)
        total_columns = max(min_columns, max_columns)
        start_index = self._column_letters_to_index(start_col)
        end_col = self._column_index_to_letters(start_index + total_columns - 1)
        cell_range = f"{self.sport}!{start_col}4:{end_col}11"
        self._write(train_info, cell_range)

    def add_optimal_lineup(self, optimal_lineup_info: list[list[Any]]) -> None:
        cell_range = f"{self.sport}!X25:AC35"
        self._write(optimal_lineup_info, cell_range)

    def write_vip_lineups(self, vip_lineups: list[dict[str, Any]]) -> bool:
        """Write the lineups to the tab; return whether anything was written."""
        if not vip_lineups:
            return False
        vip_lineups.sort(key=lambda x: x["user"].lower())
        origin = parse_range(lineup_range_for_sport(self.sport))
        start_col_index = self._column_letters_to_index(origin.start_col)

        all_lineup_values: list[list[Any]] = []
        all_formats: list[tuple[str, NumberFormat]] = []
        for vip_lineup in vip_lineups:
            values, format_plan = build_values_for_vip_lineup(vip_lineup, vip_lineup["players"])
            block_row_offset = len(all_lineup_values)
            for cell_format in format_plan:
                col_letters = self._column_index_to_letters(start_col_index + cell_format.col)
                row_number = origin.start_row + block_row_offset + cell_format.row
                all_formats.append((f"{col_letters}{row_number}", cell_format.number_format))
            values.append([None] * VIP_LINEUP_ROW_WIDTH)
            all_lineup_values.extend(values)

        end_row = origin.start_row + len(all_lineup_values) - 1
        cell_range = f"{origin.sheet}!{origin.start_col}{origin.start_row}:{origin.end_col}{end_row}"
        self._write_with_format(all_lineup_values, cell_range, all_formats)
        return True

    def get_players(self) -> list[str]:
        self._ensure_loaded()
        assert self.columns is not None
        assert self.values is not None
        return [row[self.columns.index("Name")] for row in self.values]
