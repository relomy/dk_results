"""Which golf Sport claims each DraftKings golf draft group shape (ADR-0022)."""

import pytest

from dk_results.domain.sport import GolfSport, PGAShowdownSport, PGAWeekendSport
from dk_results.lobby.draft_group_filter import select_draft_groups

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
        pytest.param(_group(900001, "(PGA TOUR)", 29, 6), GolfSport, id="classic"),
        pytest.param(_group(900002, "(PGA TOUR)", 29, 6), GolfSport, id="classic-second-event"),
        pytest.param(_group(900003, "(Birdies or Better)", 347, 347), None, id="birdies-or-better"),
        pytest.param(_group(900004, "(Round 1)", 84, 84), PGAShowdownSport, id="showdown-round-1"),
        pytest.param(_group(900005, "(Round 2)", 85, 85), PGAShowdownSport, id="showdown-round-2"),
        pytest.param(_group(900006, "(Round 3)", 86, 86), PGAShowdownSport, id="showdown-round-3"),
        pytest.param(_group(900007, "(Round 4)", 87, 87), PGAShowdownSport, id="showdown-round-4"),
        pytest.param(_group(900013, " (Round 3)", 86, 86), PGAShowdownSport, id="showdown-padded-suffix"),
        pytest.param(_group(900008, "(Round 2 Birdies or Better)", 350, 350), None, id="round-2-birdies"),
        pytest.param(_group(900009, "(Round 3 Birdies or Better)", 351, 351), None, id="round-3-birdies"),
        pytest.param(_group(900010, "(Round 4 Birdies or Better)", 352, 352), None, id="round-4-birdies"),
        pytest.param(_group(900011, "(Round 4)", 87, 87, tag=""), None, id="untagged-dp-world-tour"),
        pytest.param(_group(900012, "(Weekend PGA TOUR)", 33, 33), PGAWeekendSport, id="weekend"),
    ],
)
def test_each_golf_shape_is_claimed_by_exactly_one_class_or_none(group, claimed_by) -> None:
    claimers = [sport for sport in GOLF_SPORTS if select_draft_groups([group], sport).eligible]

    assert claimers == ([claimed_by] if claimed_by else [])
