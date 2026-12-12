"""Which golf Sport claims each DraftKings golf draft group shape (ADR-0022)."""

import pytest

from dk_results.domain.sport import GolfSport, PGAShowdownSport, PGAWeekendSport
from dk_results.lobby.draft_group_filter import filter_draft_groups

GOLF_SPORTS = (GolfSport, PGAWeekendSport, PGAShowdownSport)


def _group(draft_group_id: int, suffix: str | None, contest_type_id: int, game_type_id: int, tag: str = "Featured"):
    return {
        "DraftGroupTag": tag,
        "ContestStartTimeSuffix": suffix,
        "DraftGroupId": draft_group_id,
        "StartDateEst": "2026-12-10T07:00:00.000-05:00",
        "ContestTypeId": contest_type_id,
        "GameTypeId": game_type_id,
    }


@pytest.mark.parametrize(
    ("group", "claimed_by"),
    [
        pytest.param(_group(157303, "(PGA TOUR)", 29, 6), GolfSport, id="classic"),
        pytest.param(_group(157955, "(PGA TOUR)", 29, 6), GolfSport, id="classic-second-event"),
        pytest.param(_group(157306, "(Birdies or Better)", 347, 347), None, id="birdies-or-better"),
        pytest.param(_group(157310, "(Round 1)", 84, 84), PGAShowdownSport, id="showdown-round-1"),
        pytest.param(_group(157311, "(Round 2)", 85, 85), PGAShowdownSport, id="showdown-round-2"),
        pytest.param(_group(157317, "(Round 3)", 86, 86), PGAShowdownSport, id="showdown-round-3"),
        pytest.param(_group(157322, "(Round 4)", 87, 87), PGAShowdownSport, id="showdown-round-4"),
        pytest.param(_group(157312, "(Round 2 Birdies or Better)", 350, 350), None, id="round-2-birdies"),
        pytest.param(_group(157318, "(Round 3 Birdies or Better)", 351, 351), None, id="round-3-birdies"),
        pytest.param(_group(157323, "(Round 4 Birdies or Better)", 352, 352), None, id="round-4-birdies"),
        pytest.param(_group(157966, "(Round 4)", 87, 87, tag=""), None, id="untagged-dp-world-tour"),
        pytest.param(_group(158000, "(Weekend PGA TOUR)", 33, 33), PGAWeekendSport, id="weekend"),
    ],
)
def test_each_golf_shape_is_claimed_by_exactly_one_class_or_none(group, claimed_by) -> None:
    claimers = [sport for sport in GOLF_SPORTS if filter_draft_groups([group], sport)]

    assert claimers == ([claimed_by] if claimed_by else [])


def test_the_showdown_game_type_is_the_round() -> None:
    assert PGAShowdownSport.contest_restraint_game_type_id is None
