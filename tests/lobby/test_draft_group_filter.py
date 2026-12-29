"""Draft Group Filter rules (`select_draft_groups`) and Featured draft group selection."""

import datetime
import logging

from dk_results.domain.sport import (
    NBAShowdownSport,
    NBASport,
    NFLAfternoonSport,
    NFLSport,
    PGAShowdownSport,
    PGAWeekendSport,
    Sport,
    StartWindow,
)
from dk_results.lobby.draft_group_filter import (
    SkippedDraftGroup,
    get_featured_draft_group_ids,
    select_draft_groups,
)


def test_select_draft_groups_filters():
    class DummySport(Sport):
        name = "TEST"
        suffixes = (r"\(Main\)",)
        start_windows = (StartWindow(datetime.time(18, 0)),)
        contest_restraint_game_type_id = 99

    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Other",
                "ContestStartTimeSuffix": "(Main)",
                "DraftGroupId": 1,
                "StartDateEst": "2024-02-01T12:30:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 99,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": None,
                "DraftGroupId": 2,
                "StartDateEst": "2024-02-01T12:30:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 99,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Alt)",
                "DraftGroupId": 3,
                "StartDateEst": "2024-02-01T12:30:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 99,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Main)",
                "DraftGroupId": 4,
                "StartDateEst": "2024-02-01T12:30:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 1,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Main)",
                "DraftGroupId": 5,
                "StartDateEst": "2024-02-01T16:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 99,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Main)",
                "DraftGroupId": 6,
                "StartDateEst": "2024-02-01T20:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 99,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], DummySport).eligible
    assert result == [6]


def test_select_draft_groups_no_restraints_accepts_everything():
    """A sport with no game-type/time/suffix restraints (all default None) passes through."""

    class UnrestrictedSport(Sport):
        name = "UNRESTRICTED_TEST"

    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": None,
                "DraftGroupId": 101,
                "StartDateEst": "2024-02-01T02:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 5,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Anything)",
                "DraftGroupId": 102,
                "StartDateEst": "2024-02-01T23:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 5,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], UnrestrictedSport).eligible
    assert result == [101, 102]


def test_select_draft_groups_skips_non_featured_tag_without_suffix():
    class DummySport(Sport):
        name = "TEST_TAG_SKIP"

    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Other",
                "ContestStartTimeSuffix": None,
                "DraftGroupId": 201,
                "StartDateEst": "2024-02-01T12:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 1,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], DummySport).eligible
    assert result == []


def test_select_draft_groups_skips_a_non_featured_group_with_an_unreadable_start_without_raising():
    class DummySport(Sport):
        name = "TEST_BAD_START"

    groups = [
        {
            "DraftGroupTag": "",
            "ContestStartTimeSuffix": None,
            "DraftGroupId": 301,
            "StartDateEst": "garbage",
            "ContestTypeId": 1,
            "GameTypeId": 1,
        },
        {
            "DraftGroupTag": "Featured",
            "ContestStartTimeSuffix": None,
            "DraftGroupId": 302,
            "StartDateEst": "2024-02-01T12:00:00.000-05:00",
            "ContestTypeId": 1,
            "GameTypeId": 1,
        },
    ]

    selection = select_draft_groups(groups, DummySport)

    assert selection.eligible == [302]
    assert selection.skipped == [SkippedDraftGroup(301, None, None, "tag <<none>> is not Featured")]
    assert str(selection.skipped[0]) == "dg 301 <<none>> <<no start>>: tag <<none>> is not Featured"


def test_get_featured_draft_group_ids_uses_exact_tag_without_sport_filters():
    groups = [
        {"DraftGroupId": 1, "DraftGroupTag": "Featured"},
        {"DraftGroupId": 2, "DraftGroupTag": "featured"},
        {"DraftGroupId": 3, "DraftGroupTag": " Featured"},
    ]

    assert get_featured_draft_group_ids(groups) == {1}


def test_select_draft_groups_sport_without_start_windows_accepts_any_start(showdown_group):
    class OpenSport(Sport):
        name = "TEST"
        contest_restraint_game_type_id = 96

    groups = [
        showdown_group(1, "2026-10-18 00:05"),
        showdown_group(2, "2026-10-18 09:30"),
        showdown_group(3, "2026-10-18 23:59"),
    ]

    assert select_draft_groups(groups, OpenSport).eligible == [1, 2, 3]


def test_select_draft_groups_nfl_classic_excludes_showdown():
    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": None,
                "DraftGroupId": 41,
                "StartDateEst": "2026-09-10T13:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 1,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(ABC @ DEF)",
                "DraftGroupId": 42,
                "StartDateEst": "2026-09-10T13:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 96,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], NFLSport).eligible
    assert result == [41]


def test_select_draft_groups_nfl_classic_excludes_suffixed_draft_groups():
    """NFLSport takes no label or one weekday: these Classic-suffixed groups all get rejected."""

    def _group(draft_group_id, suffix):
        return {
            "DraftGroupTag": "Featured",
            "ContestStartTimeSuffix": suffix,
            "DraftGroupId": draft_group_id,
            "StartDateEst": "2026-09-10T13:00:00.000-05:00",
            "ContestTypeId": 1,
            "GameTypeId": 1,
        }

    response = {
        "DraftGroups": [
            _group(51, None),
            _group(52, "(Afternoon Only)"),
            _group(53, "(Thu-Mon)"),
            _group(54, "(Sun-Mon)"),
            _group(55, "(Early Only)"),
            _group(56, "(Afternoon Turbo)"),
        ]
    }

    result = select_draft_groups(response["DraftGroups"], NFLSport).eligible
    assert result == [51]


def test_select_draft_groups_nfl_afternoon_classic_only():
    """NFLAfternoonSport accepts Classic (Afternoon Only) but rejects Tiers/Snake."""
    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Afternoon Only)",
                "DraftGroupId": 61,
                "StartDateEst": "2026-09-10T13:00:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 1,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Afternoon Only)",
                "DraftGroupId": 62,
                "StartDateEst": "2026-09-10T13:00:00.000-05:00",
                "ContestTypeId": 51,
                "GameTypeId": 51,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Afternoon Only)",
                "DraftGroupId": 63,
                "StartDateEst": "2026-09-10T13:00:00.000-05:00",
                "ContestTypeId": 189,
                "GameTypeId": 189,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], NFLAfternoonSport).eligible
    assert result == [61]


def test_select_draft_groups_pga_weekend_strict():
    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Weekend PGA TOUR)",
                "DraftGroupId": 31,
                "StartDateEst": "2026-02-08T11:23:00.000-05:00",
                "ContestTypeId": 29,
                "GameTypeId": 33,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Round 3 PGA TOUR)",
                "DraftGroupId": 32,
                "StartDateEst": "2026-02-08T07:00:00.000-05:00",
                "ContestTypeId": 87,
                "GameTypeId": 87,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], PGAWeekendSport).eligible
    assert result == [31]


def test_select_draft_groups_pga_showdown_standard_only():
    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Round 4)",
                "DraftGroupId": 41,
                "StartDateEst": "2026-02-09T10:45:00.000-05:00",
                "ContestTypeId": 87,
                "GameTypeId": 87,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Late Round 4 TOUR)",
                "DraftGroupId": 42,
                "StartDateEst": "2026-02-09T12:24:00.000-05:00",
                "ContestTypeId": 154,
                "GameTypeId": 154,
            },
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": "(Round 4 DP World Tour)",
                "DraftGroupId": 43,
                "StartDateEst": "2026-02-09T10:45:00.000-05:00",
                "ContestTypeId": 87,
                "GameTypeId": 87,
            },
        ]
    }

    result = select_draft_groups(response["DraftGroups"], PGAShowdownSport).eligible
    assert result == [41]


def test_get_draft_groups_allows_suffixless():
    class DummySport(Sport):
        name = "TEST"

    response = {
        "DraftGroups": [
            {
                "DraftGroupTag": "Featured",
                "ContestStartTimeSuffix": None,
                "DraftGroupId": 1,
                "StartDateEst": "2024-02-01T12:30:00.000-05:00",
                "ContestTypeId": 1,
                "GameTypeId": 1,
            }
        ]
    }
    assert select_draft_groups(response["DraftGroups"], DummySport).eligible == [1]


# The real NBA lobby DraftGroups of 2026-12-11 (draft group, tag, game type,
# start, suffix). ContestTypeId equals GameTypeId on every NBA row.
_NBA_LOBBY_2026_12_11 = (
    (158173, "Featured", 81, "2026-12-11T20:00:00.0000000", " (SAS vs BOS)"),
    (158174, "Featured", 193, "2026-12-11T20:00:00.0000000", " (SAS vs BOS)"),
    (158175, "", 112, "2026-12-11T21:00:00.0000000", " (2H SAS vs BOS)"),
    (158217, "Featured", 70, "2026-12-12T19:00:00.0000000", None),
    (158218, "Featured", 73, "2026-12-12T19:00:00.0000000", " (NBA Tiers)"),
    (158219, "Featured", 188, "2026-12-12T19:00:00.0000000", None),
    (158220, "Featured", 343, "2026-12-12T19:00:00.0000000", " (Points)"),
    (158221, "", 70, "2026-12-12T19:30:00.0000000", " (Turbo)"),
    (158222, "", 70, "2026-12-12T20:30:00.0000000", " (Turbo)"),
    (158223, "Featured", 70, "2026-12-12T21:30:00.0000000", " (Night)"),
    (158224, "Featured", 188, "2026-12-12T21:30:00.0000000", " (Night)"),
    (158225, "Featured", 81, "2026-12-12T17:00:00.0000000", " (MIL @ MEM)"),
    (158226, "Featured", 193, "2026-12-12T17:00:00.0000000", " (MIL @ MEM)"),
    (158227, "", 81, "2026-12-12T19:00:00.0000000", " (CHA @ WAS)"),
    (158228, "", 81, "2026-12-12T20:30:00.0000000", " (NYK @ MIA)"),
    (158229, "Featured", 81, "2026-12-12T22:00:00.0000000", " (ATL @ POR)"),
    (158230, "Featured", 193, "2026-12-12T22:00:00.0000000", " (ATL @ POR)"),
    (158231, "", 112, "2026-12-12T23:00:00.0000000", " (2H ATL @ POR)"),
)


def _nba_lobby():
    return [
        {
            "DraftGroupTag": tag,
            "ContestStartTimeSuffix": suffix,
            "DraftGroupId": draft_group_id,
            "StartDateEst": start,
            "ContestTypeId": game_type,
            "GameTypeId": game_type,
        }
        for draft_group_id, tag, game_type, start, suffix in _NBA_LOBBY_2026_12_11
    ]


def test_select_draft_groups_nba_keeps_only_featured_classic():
    assert select_draft_groups(_nba_lobby(), NBASport).eligible == [158217, 158223]


def test_select_draft_groups_nba_showdown_keeps_only_featured_showdown():
    assert select_draft_groups(_nba_lobby(), NBAShowdownSport).eligible == [158173, 158225, 158229]


def _single_group_response():
    return [
        {
            "DraftGroupTag": "Featured",
            "ContestStartTimeSuffix": "(Main)",
            "DraftGroupId": 6,
            "StartDateEst": "2024-02-01T20:00:00.000-05:00",
            "ContestTypeId": 1,
            "GameTypeId": 99,
        }
    ]


def test_appended_draft_groups_are_logged_at_debug_not_info(caplog):
    class DummySport(Sport):
        name = "TEST"
        suffixes = (r"\(Main\)",)
        start_windows = (StartWindow(datetime.time(18, 0)),)
        contest_restraint_game_type_id = 99

    with caplog.at_level(logging.INFO):
        assert select_draft_groups(_single_group_response(), DummySport).eligible == [6]
    assert not any("Append" in m for m in caplog.messages)

    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        select_draft_groups(_single_group_response(), DummySport)
    appended = [r for r in caplog.records if "Append" in r.getMessage()]
    assert [r.levelno for r in appended] == [logging.DEBUG]
