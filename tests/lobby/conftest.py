"""Builders for DraftKings NFL Showdown lobby rows, shared by the overlap tests."""

import datetime
from zoneinfo import ZoneInfo

import pytest

_EASTERN = ZoneInfo("America/New_York")


@pytest.fixture
def showdown_group():
    """Build one upcoming-lobby draft group: ``showdown_group(id, "2026-12-27 13:00", "GB @ CHI", featured=True)``."""

    def build(draft_group_id, start, game="DAL @ GB", *, featured=True, suffix=None, game_type=96):
        return {
            "DraftGroupTag": "Featured" if featured else "",
            "ContestStartTimeSuffix": suffix or f" ({game})",
            "DraftGroupId": draft_group_id,
            "StartDateEst": f"{start.replace(' ', 'T')}:00.0000000",
            "ContestTypeId": game_type,
            "GameTypeId": game_type,
        }

    return build


@pytest.fixture
def showdown_contest():
    """Build one lobby contest row (upcoming or live) as DraftKings sends it: a single-entry double up."""

    def build(dk_id, draft_group_id, start, entries, *, fee=25, game="DAL @ GB", max_entries_per_user=1, game_type=96):
        moment = datetime.datetime.fromisoformat(start).replace(tzinfo=_EASTERN)
        return {
            "sd": f"/Date({int(moment.timestamp() * 1000)})/",
            "n": f"NFL Showdown Single Entry ${fee} Double Up ({game})",
            "id": dk_id,
            "dg": draft_group_id,
            "po": 1000.0,
            "m": entries,
            "a": fee,
            "ec": 0,
            "mec": max_entries_per_user,
            "attr": {"IsDoubleUp": "true", "IsGuaranteed": "true"},
            "gameType": "Showdown Captain Mode",
            "gameTypeId": game_type,
        }

    return build
