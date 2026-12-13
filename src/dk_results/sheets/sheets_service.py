"""Factory for building SheetClient instances for dk_results."""

import logging
import os
from collections.abc import Callable
from typing import Any

from dfs_common.sheets import SheetClient, service_account_provider

from dk_results.domain.sport import get_sheet_name

from .dfs_sheet_service import DfsSheetService
from .no_sheet import NoSheet


def _resolve_spreadsheet_id(spreadsheet_id: str | None) -> str | None:
    if spreadsheet_id is not None:
        return spreadsheet_id
    return os.getenv("SPREADSHEET_ID")


def _make_sheet_client(
    spreadsheet_id: str | None = None,
    *,
    session: Any | None = None,
    credentials_provider: Any | None = None,
    logger: logging.Logger | None = None,
) -> SheetClient:
    resolved_spreadsheet_id = _resolve_spreadsheet_id(spreadsheet_id)
    if resolved_spreadsheet_id is None:
        raise RuntimeError("SPREADSHEET_ID is not set.")
    if credentials_provider is None and session is None:
        credentials_provider = service_account_provider("client_secret.json")
    return SheetClient(
        spreadsheet_id=resolved_spreadsheet_id,
        session=session,
        credentials_provider=credentials_provider,
        logger=logger,
    )


def fetch_sheet_gids(spreadsheet_id: str | None = None, *, session: Any | None = None) -> dict[str, int]:
    client = _make_sheet_client(spreadsheet_id=spreadsheet_id, session=session)
    return client.get_sheet_gids()


def build_dfs_sheet_service(
    sport: str,
    *,
    spreadsheet_id: str | None = None,
    session: Any | None = None,
    credentials_provider: Any | None = None,
    logger: logging.Logger | None = None,
) -> DfsSheetService:
    client = _make_sheet_client(
        spreadsheet_id=spreadsheet_id,
        session=session,
        credentials_provider=credentials_provider,
        logger=logger,
    )
    return DfsSheetService(client, sport)


def sheet_for_sport(
    sport: str,
    builder: Callable[[str], DfsSheetService] = build_dfs_sheet_service,
) -> DfsSheetService | NoSheet:
    """Return the sport's sheet service, or ``NoSheet`` when its ``sheet_name`` is ``None``.

    ``builder`` receives the Sheet tab name; tests pass a fake instead of patching a global.
    """
    sheet_name = get_sheet_name(sport)
    if sheet_name is None:
        return NoSheet()
    return builder(sheet_name)
