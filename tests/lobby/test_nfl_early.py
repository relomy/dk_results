"""NFLEarly: the untagged (Early Only) slate, and what it leaves the other NFL sports (ADR-0012)."""

import json
import sys
from typing import cast

import pytest
import requests

from dk_results.cli.find_new_double_ups import parse_args
from dk_results.domain.sport import (
    NFLAfternoonSport,
    NFLEarlySport,
    NFLShowdownSport,
    NFLSport,
    get_sport_choices,
    iter_sports,
)
from dk_results.draftkings.client import DraftKings
from dk_results.lobby.draft_group_filter import select_draft_groups
from dk_results.paths import repo_file
from dk_results.services.snapshot_v3.models.envelope import contract_violations


def _group(group_id: int, suffix: str | None, *, start: str = "13:00", game_type: int = 1, tag: str = ""):
    return {
        "DraftGroupTag": tag,
        "ContestStartTimeSuffix": suffix,
        "DraftGroupId": group_id,
        "StartDateEst": f"2027-01-03T{start}:00.0000000",
        "ContestTypeId": 21,
        "GameTypeId": game_type,
    }


# The shape of the lobby for Sunday 2027-01-03: only the main and Afternoon Only slates are Featured.
_LOBBY = [
    _group(1, None, tag="Featured"),
    _group(2, " (Early Only)"),
    _group(3, " (Afternoon Only)", start="16:05", tag="Featured"),
    _group(4, " (Early Only)", game_type=51),
    _group(5, " (Early Only)", game_type=189),
    _group(6, " (Sun-Mon)"),
    _group(7, " (Afternoon Turbo)", start="16:25"),
    _group(8, " (KC @ LV)", start="20:20", game_type=96, tag="Featured"),
    _group(9, None),
]


@pytest.mark.parametrize(
    ("sport", "tracked"),
    [(NFLEarlySport, [2]), (NFLSport, [1]), (NFLAfternoonSport, [3]), (NFLShowdownSport, [8])],
    ids=lambda value: getattr(value, "name", None),
)
def test_each_nfl_sport_selects_only_its_own_slate(sport, tracked) -> None:
    assert select_draft_groups(_LOBBY, sport).eligible == tracked


def test_nfl_early_still_selects_its_slate_if_draftkings_tags_it_featured() -> None:
    assert select_draft_groups([_group(2, "(Early Only)", tag="Featured")], NFLEarlySport).eligible == [2]


def test_only_nfl_early_accepts_untagged_slates_without_an_overlap_rule() -> None:
    assert [s.name for s in iter_sports() if not s.requires_featured_tag] == ["NFLEarly"]


def test_nfl_early_downloads_the_nfl_salary_file(tmp_path) -> None:
    class _Response:
        status_code = 200
        text = "Name"

    class _Session:
        url = ""

        def get(self, url, **_kwargs):
            self.url = url
            return _Response()

    session = _Session()
    DraftKings(session=cast(requests.Session, session)).download_salary_csv(
        "NFLEarly", 2, str(tmp_path / "salaries.csv")
    )

    assert "contestTypeId=21&draftGroupId=2" in session.url


def test_find_new_double_ups_accepts_both_early_and_afternoon(monkeypatch) -> None:
    monkeypatch.setattr(sys, "argv", ["prog", "--sport", "NFLEarly", "NFLAfternoon"])

    assert parse_args(get_sport_choices()).sport == ["NFLEarly", "NFLAfternoon"]


def test_the_contract_accepts_nflearly_and_nflafternoon() -> None:
    envelope = json.loads(repo_file("contract", "goldens", "nfl_mid_slate.json").read_text(encoding="utf-8"))
    payload = envelope["sports"]["nfl"]
    upcoming = {
        "contest_id": "1",
        "contest_key": "nflearly:1",
        "name": "Main",
        "draftkings_sport": "NFL",
        "start_time": "2027-01-03T18:00:00Z",
        "draftkings_url": "https://www.draftkings.com/contest/gamecenter/1#/",
        "vips": [],
        "vips_complete": False,
    }
    envelope["sports"] = {"nflearly": payload, "nflafternoon": payload}
    envelope["upcoming_contests"] = {"nflearly": upcoming, "nflafternoon": upcoming}

    assert contract_violations(envelope) == []
