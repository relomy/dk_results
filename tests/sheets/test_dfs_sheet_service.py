from __future__ import annotations

import datetime
import json
from typing import Any
from urllib.parse import unquote

from dfs_common.sheets import NumberFormat, SheetClient

from dk_results.domain.dfs_sheet_domain import CellFormat
from dk_results.sheets.dfs_sheet_service import DfsSheetService
from dk_results.sheets.sheets_service import build_dfs_sheet_service, fetch_sheet_gids


class RecordingClient(SheetClient):
    """Records the exact SheetClient calls DfsSheetService makes, without exercising the Sheets API."""

    def __init__(self, values_by_range: dict[str, list[list[Any]]] | None = None) -> None:
        super().__init__(spreadsheet_id="sheet-id", session=FakeSession())
        self.values_by_range = values_by_range or {}
        self.calls: list[tuple[Any, ...]] = []
        self.write_values_calls: list[tuple[list[list[Any]], str, str]] = []
        self.write_values_with_format_calls: list[tuple[list[list[Any]], str, list[tuple[str, NumberFormat]], str]] = []

    def get_values(self, cell_range: str) -> list[list[Any]]:
        self.calls.append(("get_values", cell_range))
        return self.values_by_range.get(cell_range, [])

    def write_values(self, values: list[list[Any]], cell_range: str, value_input_option: str = "<default>") -> None:
        self.calls.append(("write_values", cell_range))
        self.write_values_calls.append((values, cell_range, value_input_option))

    def write_values_with_format(
        self,
        values: list[list[Any]],
        cell_range: str,
        formats: list[tuple[str, NumberFormat]],
        value_input_option: Any = "<default>",
    ) -> None:
        self.calls.append(("write_values_with_format", cell_range))
        self.write_values_with_format_calls.append((values, cell_range, formats, value_input_option))

    def clear_range(self, cell_range: str) -> None:
        self.calls.append(("clear_range", cell_range))

    def find_sheet_id(self, title: str, *, partial: bool = False) -> int | None:
        self.calls.append(("find_sheet_id", title, partial))
        return 42


def _recording_service(sport: str, values_by_range=None) -> tuple[DfsSheetService, RecordingClient]:
    client = RecordingClient(values_by_range)
    return DfsSheetService(client, sport), client


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self.content = json.dumps(payload).encode()

    def json(self):
        return json.loads(self.content)


class FakeSession:
    """Stands in for google-auth's ``AuthorizedSession``: records each request and answers with canned JSON."""

    def __init__(self, values_by_range=None, sheets_metadata=None):
        self.values_by_range = values_by_range or {}
        self.sheets_metadata = sheets_metadata or []
        self.calls = []
        self.updated = []
        self.cleared = []
        self.gets = []

    def request(self, method, url, params=None, json=None, timeout=None):
        self.calls.append((method, url, params, json))
        _, is_values, encoded_range = url.partition("/values/")
        if is_values:
            return FakeResponse(self._values(method, encoded_range, json))
        if method == "GET":  # spreadsheet metadata
            return FakeResponse({"sheets": self.sheets_metadata})
        raise AssertionError(f"Unexpected request: {method} {url}")

    def _values(self, method, encoded_range, body):
        if method == "GET":
            cell_range = unquote(encoded_range)
            self.gets.append(cell_range)
            return {"values": self.values_by_range.get(cell_range, [])}
        if method == "PUT":
            self.updated.append((unquote(encoded_range), body))
            return {"updatedCells": sum(len(row) for row in (body or {}).get("values", []))}
        if method == "POST" and encoded_range.endswith(":clear"):
            cell_range = unquote(encoded_range.removesuffix(":clear"))
            self.cleared.append(cell_range)
            return {"clearedRange": cell_range}
        raise AssertionError(f"Unexpected values request: {method} {encoded_range}")


def _make_service(sport, values_by_range=None, sheets_metadata=None):
    session = FakeSession(values_by_range=values_by_range, sheets_metadata=sheets_metadata)
    client = SheetClient(spreadsheet_id="sheet-id", session=session)
    return DfsSheetService(client, sport), session


def test_service_init_and_get_players():
    values_by_range = {
        "NBA!A1:H1": [["Name", "Other"]],
        "NBA!A2:H": [["Alice", "x"], ["Bob", "y"]],
    }
    sheet, _session = _make_service("NBA", values_by_range=values_by_range)

    assert sheet.get_players() == ["Alice", "Bob"]


def test_service_clear_and_write_methods():
    values_by_range = {
        "NBA!A1:H1": [["Name"]],
        "NBA!A2:H": [["Alice"]],
    }
    sheet, session = _make_service("NBA", values_by_range=values_by_range)

    sheet.clear_standings()
    sheet.clear_lineups()
    sheet.write_players([["A"]])
    sheet.write_column("F", [["B"]])
    sheet.write_columns("F", "J", [["C", "D", "E", "F", "G"]])

    assert session.cleared == ["NBA!A2:H", "NBA!J3:W999"]
    assert session.updated[0][0] == "NBA!A2:H"
    assert session.updated[1][0] == "NBA!F2:F"
    assert session.updated[2][0] == "NBA!F2:J"


def test_write_players_without_format_plan_uses_plain_write_range():
    values_by_range = {
        "NBA!A1:H1": [["Name"]],
        "NBA!A2:H": [["Alice"]],
    }
    sheet, session = _make_service("NBA", values_by_range=values_by_range)

    sheet.write_players([["A", 8000]])

    assert session.updated[-1][0] == "NBA!A2:H"


def test_write_players_with_format_plan_writes_values_with_format():
    sheet, client = _recording_service("NBA")

    sheet.write_players(
        (
            ("PG", "Alpha", "TeamA", "vs. TeamB", 8000, 0.1, 50, 6.25),
            ("SG", "Beta", "TeamC", "at TeamD", 7000, 0.2, 40, 5.71),
        ),
        [
            CellFormat(row=0, col=4, number_format=NumberFormat.CURRENCY),
            CellFormat(row=1, col=4, number_format=NumberFormat.CURRENCY),
        ],
    )

    # data_range_for_sport("NBA") is "NBA!A2:H"; 2 rows -> A2:H3. Tuple rows are
    # coerced to lists and the write is USER_ENTERED.
    assert client.write_values_calls == []
    assert client.write_values_with_format_calls == [
        (
            [
                ["PG", "Alpha", "TeamA", "vs. TeamB", 8000, 0.1, 50, 6.25],
                ["SG", "Beta", "TeamC", "at TeamD", 7000, 0.2, 40, 5.71],
            ],
            "NBA!A2:H3",
            [("E2", NumberFormat.CURRENCY), ("E3", NumberFormat.CURRENCY)],
            "USER_ENTERED",
        )
    ]
    values, _cell_range, formats, _option = client.write_values_with_format_calls[0]
    assert all(type(row) is list for row in values)
    assert type(formats) is list


def test_write_players_with_empty_format_plan_uses_plain_write_range():
    sheet, client = _recording_service("NBA")

    sheet.write_players([], [])

    assert client.write_values_with_format_calls == []
    assert client.write_values_calls == [([], "NBA!A2:H", "USER_ENTERED")]


def test_plain_writes_coerce_rows_to_lists_with_user_entered():
    sheet, client = _recording_service("NBA")

    sheet.write_players((("A", 8000),))
    sheet.write_column("F", (("B",),))
    sheet.write_columns("F", "J", (("C", "D"),))
    sheet.add_last_updated(datetime.datetime(2024, 1, 2, 3, 4, 5))
    sheet.add_contest_details("Contest", 10)
    sheet.add_min_cash(5)
    sheet.add_non_cashing_info([["A", "B"]])
    sheet.add_train_info([["C", "D"]])
    sheet.add_optimal_lineup([["E", "F"]])

    assert client.write_values_calls == [
        ([["A", 8000]], "NBA!A2:H", "USER_ENTERED"),
        ([["B"]], "NBA!F2:F", "USER_ENTERED"),
        ([["C", "D"]], "NBA!F2:J", "USER_ENTERED"),
        ([["Last Updated", "", "2024-01-02 03:04:05"]], "NBA!L1:Q1", "USER_ENTERED"),
        ([[10, "Contest"]], "NBA!X1:Y1", "USER_ENTERED"),
        ([[5]], "NBA!W1:W1", "USER_ENTERED"),
        ([["A", "B"]], "NBA!X3:Y16", "USER_ENTERED"),
        ([["C", "D"]], "NBA!AA4:AM11", "USER_ENTERED"),
        ([["E", "F"]], "NBA!X25:AC35", "USER_ENTERED"),
    ]
    assert all(type(row) is list for values, _range, _option in client.write_values_calls for row in values)
    assert client.write_values_with_format_calls == []


def test_reads_clears_and_sheet_lookup_call_client_directly():
    sheet, client = _recording_service(
        "NBA",
        values_by_range={"NBA!A1:H1": [["Name", "Other"]], "NBA!A2:H": [["Alice", "x"]]},
    )

    assert sheet.get_players() == ["Alice"]
    sheet.clear_standings()
    sheet.clear_lineups()
    assert sheet.find_sheet_id("NBA", partial=True) == 42

    assert client.calls == [
        ("get_values", "NBA!A1:H1"),
        ("get_values", "NBA!A2:H"),
        ("clear_range", "NBA!A2:H"),
        ("clear_range", "NBA!J3:W999"),
        ("find_sheet_id", "NBA", True),
    ]


def test_service_header_writes():
    values_by_range = {
        "NBA!A1:H1": [["Name"]],
        "NBA!A2:H": [["Alice"]],
    }
    sheet, session = _make_service("NBA", values_by_range=values_by_range)

    sheet.add_last_updated(datetime.datetime(2024, 1, 2, 3, 4, 5))
    sheet.add_contest_details("Contest", 10)
    sheet.add_min_cash(5)
    sheet.add_non_cashing_info([["A", "B"]])
    sheet.add_train_info([["C", "D"]])
    sheet.add_optimal_lineup([["E", "F"]])

    ranges = [call[0] for call in session.updated]
    assert "NBA!L1:Q1" in ranges
    assert "NBA!X1:Y1" in ranges
    assert "NBA!W1:W1" in ranges
    assert "NBA!X3:Y16" in ranges
    assert "NBA!AA4:AM11" in ranges
    assert "NBA!X25:AC35" in ranges


def test_write_vip_lineups_writes_values_with_format():
    sheet, client = _recording_service("NBA")

    written = sheet.write_vip_lineups(
        [
            {
                "user": "vipA",
                "pmr": 1,
                "players": [],
            }
        ]
    )

    assert (written, client.write_values_calls) == (True, [])
    [(values, cell_range, formats, value_input_option)] = client.write_values_with_format_calls
    # Block has no players: user row (3), header row (4), footer row (5),
    # blank separator (6) -> NBA!J3:W6. Rows and formats are lists, USER_ENTERED.
    assert (cell_range, value_input_option, len(values)) == ("NBA!J3:W6", "USER_ENTERED", 4)
    assert set(map(type, values)) | {type(formats)} == {list}
    assert formats == [("M5", NumberFormat.CURRENCY), ("N5", NumberFormat.DECIMAL(1))]


def test_write_vip_lineups_translates_format_plan_to_absolute_ranges():
    sheet, client = _recording_service("NBA")

    sheet.write_vip_lineups(
        [
            {
                "user": "vipA",
                "pmr": 1,
                "rank": 1,
                "salary": 12000,
                "pts": 100,
                "players": [
                    {"pos": "PG", "name": "Alpha", "ownership": 0.1, "salary": 8000, "pts": 50},
                ],
            }
        ]
    )

    assert len(client.write_values_with_format_calls) == 1
    values, cell_range, formats, value_input_option = client.write_values_with_format_calls[0]

    # Rows: 0=user(J3), 1=header(J4), 2=Alpha(J5), 3=footer(J6), 4=blank(J7).
    # Column offsets from the block's start column (J): Own=2(L), Salary=3(M),
    # Pts=4(N), Value=5(O). The footer row has no Value cell.
    assert (cell_range, value_input_option) == ("NBA!J3:W7", "USER_ENTERED")
    assert formats == [
        ("L5", NumberFormat.PERCENT),
        ("M5", NumberFormat.CURRENCY),
        ("N5", NumberFormat.DECIMAL(1)),
        ("O5", NumberFormat.DECIMAL(1)),
        ("M6", NumberFormat.CURRENCY),
        ("N6", NumberFormat.DECIMAL(1)),
    ]
    assert values[2][3] == 8000  # Alpha's Salary value
    assert values[3][3] == 12000  # footer's remaining-salary value


def test_write_vip_lineups_with_no_lineups_is_a_no_op():
    sheet, client = _recording_service("NBA")

    assert sheet.write_vip_lineups([]) is False
    assert client.calls == []


def test_add_train_info_expands_range_for_wide_rows():
    values_by_range = {
        "MLB!A1:H1": [["Name"]],
        "MLB!A2:H": [["Alice"]],
    }
    sheet, session = _make_service("MLB", values_by_range=values_by_range)

    sheet.add_train_info(
        [
            [
                "Rank",
                "Users",
                "Score",
                "PMR",
                "P1",
                "P2",
                "P3",
                "P4",
                "P5",
                "P6",
                "P7",
                "P8",
                "P9",
                "P10",
            ]
        ]
    )

    assert session.updated[0][0] == "MLB!AA4:AN11"


def test_build_dfs_sheet_service_uses_injected_session():
    session = FakeSession()
    sheet = build_dfs_sheet_service("NBA", session=session, spreadsheet_id="sheet-id")

    sheet.write_column("A", [["X"]])

    assert session.updated[0][0] == "NBA!A2:A"


def test_fetch_sheet_gids_maps_titles_to_ids_with_one_masked_metadata_request():
    session = FakeSession(
        sheets_metadata=[
            {"properties": {"title": "NBA", "sheetId": 7}},
            {"properties": {"title": "MLB", "sheetId": 0}},
        ]
    )

    assert fetch_sheet_gids("sheet-id", session=session) == {"NBA": 7, "MLB": 0}
    assert session.calls == [
        (
            "GET",
            "https://sheets.googleapis.com/v4/spreadsheets/sheet-id",
            {"fields": "sheets.properties(sheetId,title,gridProperties(rowCount,columnCount))"},
            None,
        )
    ]
