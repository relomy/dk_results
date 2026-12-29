"""Which NFL Sport claims each labelled Classic main slate (ADR-0012)."""

import pytest

from dk_results.domain.sport import NFLAfternoonSport, NFLSport
from dk_results.lobby.draft_group_filter import select_draft_groups


def _group(start: str, suffix: str | None, game_type_id: int = 1, tag: str = "Featured", group_id: int = 1):
    return {
        "DraftGroupTag": tag,
        "ContestStartTimeSuffix": suffix,
        "DraftGroupId": group_id,
        "StartDateEst": f"{start}:00.000-05:00",
        "ContestTypeId": 21,
        "GameTypeId": game_type_id,
    }


@pytest.mark.parametrize(
    ("group", "tracked"),
    [
        pytest.param(_group("2026-01-03T16:30", "(Sat)"), True, id="sat-jan-3"),
        pytest.param(_group("2026-01-10T16:30", "(Sat)"), True, id="sat-jan-10"),
        pytest.param(_group("2026-01-11T13:00", "(Sun)"), True, id="sun"),
        pytest.param(_group("2026-11-26T13:00", "(Thu)"), True, id="thu"),
        pytest.param(_group("2026-12-19T17:00", "(Sat)"), True, id="sat-dec-19"),
        pytest.param(_group("2026-12-25T13:00", "(Fri)"), True, id="fri"),
        pytest.param(_group("2026-12-26T16:30", "(Sat)"), True, id="sat-dec-26"),
        pytest.param(_group("2026-01-10T16:30", "(Sat-Mon)"), False, id="day-range"),
        pytest.param(_group("2026-01-18T15:00", "(Sun Only)"), False, id="extra-word"),
        pytest.param(_group("2026-11-26T16:30", "(Afternoon)"), False, id="afternoon"),
        pytest.param(_group("2026-01-18T13:00", "(Afternoon Only)"), False, id="afternoon-only"),
        pytest.param(_group("2026-01-18T13:00", None), True, id="unlabelled"),
        pytest.param(_group("2026-01-03T16:30", "(Sat)", game_type_id=51), False, id="tiers"),
        pytest.param(_group("2026-01-03T16:30", "(Sat)", game_type_id=189), False, id="snake"),
        pytest.param(_group("2026-01-03T16:30", "(Sat)", tag=""), False, id="not-featured"),
    ],
)
def test_nfl_tracks_only_unlabelled_or_single_weekday_classic_featured_slates(group, tracked) -> None:
    assert select_draft_groups([group], NFLSport).eligible == ([group["DraftGroupId"]] if tracked else [])


def test_nfl_afternoon_still_selects_only_its_own_slate() -> None:
    groups = [
        _group("2026-11-26T13:00", "(Thu)", group_id=1),
        _group("2026-11-26T16:30", "(Afternoon Only)", group_id=2),
        _group("2026-11-26T16:30", None, group_id=3),
    ]

    assert select_draft_groups(groups, NFLAfternoonSport).eligible == [2]
