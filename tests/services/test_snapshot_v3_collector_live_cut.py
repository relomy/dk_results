"""DataGolf's chances and the Cut distribution through ``collect_snapshot``, from a fake field."""

from typing import Any

import pytest
import requests
from read_datagolf.live import LiveField

from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from tests.services.live_golf_payload import cut_record, golfer_record, live_golf_field

_LOGGER = "dk_results.services.snapshot_v3.live_golf"
# Assumed: the only capture had ``cut`` "no", so what DataGolf sends with a cut in play is unverified.
_CUT_IN_PLAY = {"cut": "65 and ties", "cut_rounds": 2}


def _serving(*records: dict[str, Any], **sections: Any) -> LiveGolfSource:
    field = live_golf_field(*records, **sections)
    return LiveGolfSource(lambda: field)


def _chances(bundle: SourceBundle) -> dict:
    (row,) = bundle.players
    return {key: value for key, value in row["live_golf"].items() if key.endswith("_pct")}


def test_datagolfs_fractions_are_emitted_as_percentage_points(collect_golf) -> None:
    record = golfer_record("Rahm, Jon", 10003, win=0.123456, top5=0.333333, top10=0.5, top20=0.666666)

    bundle = collect_golf(["Jon Rahm"], live_golf=_serving(record))

    assert _chances(bundle) == {"win_pct": 12.35, "top5_pct": 33.33, "top10_pct": 50.0, "top20_pct": 66.67}


def test_a_probability_outside_zero_to_one_is_clamped(collect_golf) -> None:
    # The real capture has a probability a hair over 1; the others are further out than rounding hides.
    record = golfer_record("Rahm, Jon", 10003, win=-0.2, top5=1.00000000000003, top10=1.2, top20=0)

    bundle = collect_golf(["Jon Rahm"], live_golf=_serving(record))

    assert _chances(bundle) == {"win_pct": 0.0, "top5_pct": 100.0, "top10_pct": 100.0, "top20_pct": 0.0}


def test_a_probability_datagolf_did_not_send_as_a_number_is_omitted(collect_golf) -> None:
    record = golfer_record("Rahm, Jon", 10003, win=float("nan"), top5=float("inf"), top10=float("-inf"))
    del record["top20"]

    bundle = collect_golf(["Jon Rahm"], live_golf=_serving(record))

    assert _chances(bundle) == {}


@pytest.mark.parametrize(
    "cut_info",
    [
        pytest.param({"cut": "no", "cut_rounds": -1}, id="cut_is_no"),
        pytest.param({}, id="empty_cut_info"),
        pytest.param(None, id="no_cut_info"),
    ],
)
def test_with_no_cut_in_play_there_is_no_make_cut_chance(collect_golf, cut_info) -> None:
    live_golf = _serving(golfer_record("Rahm, Jon", 10003, cut=0.8), cut_info=cut_info)

    bundle = collect_golf(["Jon Rahm"], live_golf=live_golf)

    assert "make_cut_pct" not in _chances(bundle)


def test_with_a_cut_in_play_a_golfer_carries_the_make_cut_chance(collect_golf) -> None:
    live_golf = _serving(golfer_record("Rahm, Jon", 10003, cut=0.81234), cut_info=_CUT_IN_PLAY)

    bundle = collect_golf(["Jon Rahm"], live_golf=live_golf)

    assert _chances(bundle)["make_cut_pct"] == 81.23


def test_the_cut_distribution_is_sorted_by_score_in_percentage_points(collect_golf) -> None:
    cuts = [cut_record(1.0, 0.251234), cut_record(-2.0, 1.00000000000003), cut_record(0.0, -0.01)]
    live_golf = _serving(golfer_record("Rahm, Jon", 10003), cut_info=_CUT_IN_PLAY, cuts=cuts)

    bundle = collect_golf(["Jon Rahm"], live_golf=live_golf)

    assert bundle.live_cut == {
        "distribution": [
            {"score_to_par": -2.0, "pct": 100.0},
            {"score_to_par": 0.0, "pct": 0.0},
            {"score_to_par": 1.0, "pct": 25.12},
        ],
        "as_of": "2026-10-04T11:56:30Z",
    }


_UNUSABLE_CUTS = [
    cut_record(float("nan"), 0.5),
    cut_record(float("inf"), 0.5),
    cut_record(1.0, float("nan")),
    {"prob": 0.5},
    {"Score": 2.0},
]


def test_a_cut_entry_without_a_score_and_a_probability_is_dropped(collect_golf) -> None:
    cuts = [*_UNUSABLE_CUTS, cut_record(-1.0, 0.5)]
    live_golf = _serving(golfer_record("Rahm, Jon", 10003), cut_info=_CUT_IN_PLAY, cuts=cuts)

    bundle = collect_golf(["Jon Rahm"], live_golf=live_golf)

    assert bundle.live_cut["distribution"] == [{"score_to_par": -1.0, "pct": 50.0}]


@pytest.mark.parametrize("cuts", [[], _UNUSABLE_CUTS], ids=["none", "all_unusable"])
def test_with_no_usable_cut_entry_there_is_no_cut_distribution(collect_golf, cuts) -> None:
    live_golf = _serving(golfer_record("Rahm, Jon", 10003, cut=0.8), cut_info=_CUT_IN_PLAY, cuts=cuts)

    bundle = collect_golf(["Jon Rahm"], live_golf=live_golf)

    assert bundle.live_cut is None
    assert _chances(bundle)["make_cut_pct"] == 80.0


@pytest.mark.parametrize("cut_info", [{"cut": "no", "cut_rounds": -1}, None], ids=["cut_is_no", "no_cut_info"])
def test_with_no_cut_in_play_there_is_no_cut_distribution_and_nothing_is_logged(collect_golf, caplog, cut_info) -> None:
    caplog.set_level("INFO", logger=_LOGGER)

    bundle = collect_golf(["Jon Rahm"], live_golf=_serving(golfer_record("Rahm, Jon", 10003), cut_info=cut_info))

    assert bundle.live_cut is None
    assert not [record for record in caplog.records if record.name == _LOGGER]


def test_a_failed_fetch_leaves_out_the_cut_distribution(collect_golf) -> None:
    def fail() -> LiveField:
        raise requests.ReadTimeout("read timed out")

    bundle = collect_golf(["Jon Rahm"], live_golf=LiveGolfSource(fail))

    assert bundle.live_cut is None


def test_with_no_golfer_matched_the_cut_distribution_is_left_out_too(collect_golf) -> None:
    # A field that matches nobody is a dropped feed, such as another tournament's.
    live_golf = _serving(golfer_record("Rahm, Jon", 10003), cut_info=_CUT_IN_PLAY)

    bundle = collect_golf(["Sahith Theegala"], live_golf=live_golf)

    assert bundle.live_cut is None


def test_a_pool_matching_under_half_carries_neither_live_golf_nor_cut_distribution(collect_golf) -> None:
    # One match in three trips the match gate, so the matched golfer's row is left without too.
    live_golf = _serving(golfer_record("Rahm, Jon", 10003), cut_info=_CUT_IN_PLAY)

    bundle = collect_golf(["Jon Rahm", "Absent Entrant1", "Absent Entrant2"], live_golf=live_golf)

    assert [row for row in bundle.players if "live_golf" in row] == []
    assert bundle.live_cut is None


def test_a_sport_that_is_not_golf_carries_no_cut_distribution(collect_golf) -> None:
    live_golf = _serving(golfer_record("Rahm, Jon", 10003), cut_info=_CUT_IN_PLAY)

    bundle = collect_golf(["Jon Rahm"], live_golf=live_golf, sport="NBA")

    assert bundle.live_cut is None
