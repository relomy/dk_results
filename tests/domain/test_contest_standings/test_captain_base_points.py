import pytest

from dk_results.domain.contest_standings import _accumulate_player_stats, base_points
from dk_results.domain.sport import NBAShowdownSport, NBASport, NFLShowdownSport


def _stat_row(name: str, position: str, ownership: str, fpts: str) -> list[str]:
    return ["", "", "", "", "", "", "", name, position, ownership, fpts]


def _aggregate(sport, rows):
    aggregated: dict = {}
    for row in rows:
        _accumulate_player_stats(sport, row, aggregated)
    return aggregated


def test_slot_multiplier_is_one_and_a_half_for_captain_only():
    assert NFLShowdownSport.slot_multiplier("CPT") == 1.5
    assert NFLShowdownSport.slot_multiplier("FLEX") == 1
    assert NBAShowdownSport.slot_multiplier("UTIL") == 1
    assert NBASport.slot_multiplier("PG") == 1


@pytest.mark.parametrize(("captain", "base"), [(38.62, 25.75), (22.88, 15.25), (35.7, 23.8), (15.38, 10.25)])
def test_base_points_recovers_the_two_decimal_base(captain, base):
    assert base_points(NFLShowdownSport, "CPT", captain) == base


def test_pool_points_use_the_flex_row_when_the_player_is_also_captain():
    rows = [
        _stat_row("Jakobi Meyers", "FLEX", "69.21%", "23.8"),
        _stat_row("Jakobi Meyers", "CPT", "14.71%", "35.7"),
    ]
    agg = _aggregate(NFLShowdownSport, rows)["Jakobi Meyers"]
    assert agg["fpts"] == 23.8
    assert agg["ownership_pct_sum"] == pytest.approx(83.92)


def test_pool_points_use_the_util_row_for_nba_showdown():
    rows = [
        _stat_row("Carter Bryant", "CPT", "1.10%", "22.88"),
        _stat_row("Carter Bryant", "UTIL", "78.02%", "15.25"),
    ]
    assert _aggregate(NBAShowdownSport, rows)["Carter Bryant"]["fpts"] == 15.25


def test_captain_only_player_is_divided_back_to_base_points():
    agg = _aggregate(NFLShowdownSport, [_stat_row("Captain Only", "CPT", "2.00%", "38.62")])["Captain Only"]
    assert agg["fpts"] is None
    assert agg["captain_fpts"] == 25.75


def test_classic_sport_keeps_the_max_of_its_rows():
    rows = [_stat_row("Tom Brady", "QB", "40.00%", "20"), _stat_row("Tom Brady", "FLEX", "25.00%", "20.5")]
    assert _aggregate(NBASport, rows)["Tom Brady"]["fpts"] == 20.5


def test_pool_row_value_divides_base_points_by_salary():
    import logging

    from dk_results.domain.contest_standings import _apply_aggregated_player_stats
    from dk_results.domain.player import Player

    def make(name):
        return Player(name, "WR", "FLEX", 5000, "A@B 01:00PM ET", "A")

    players = {"Captain Only": make("Captain Only"), "Meyers": make("Meyers")}
    aggregated = _aggregate(
        NFLShowdownSport,
        [
            _stat_row("Captain Only", "CPT", "2.00%", "38.62"),
            _stat_row("Meyers", "FLEX", "69.21%", "23.8"),
            _stat_row("Meyers", "CPT", "14.71%", "35.7"),
        ],
    )
    _apply_aggregated_player_stats(NFLShowdownSport, players, aggregated, logging.getLogger("t"))
    assert players["Captain Only"].fpts == 25.75
    assert players["Captain Only"].value == pytest.approx(25.75 / 5)
    assert players["Meyers"].fpts == 23.8
