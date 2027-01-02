"""How many lineup requests the snapshot job makes, and what it does when DraftKings rejects a pair."""

from __future__ import annotations

import itertools
import logging

import pytest
import requests

HOUR = range(0, 60, 5)
_LOGGERS = ("dk_results.stat_lines.refresh", "dk_results.entry_requests")


def test_an_hour_of_4_vips_and_13_extras_is_52_requests(contest, run):
    for minute in HOUR:
        run(contest, minute)

    assert len(contest.asked) == 52
    assert len(contest.extra_requests()) == 4 * 7
    # 13 extras are six pairs and one single; every VIP request is a pair.
    assert sorted(len(keys) for keys in contest.asked[2:9]) == [1, 2, 2, 2, 2, 2, 2]
    assert all(len(keys) == 2 for keys in contest.asked if set(keys) <= set(contest.vip_keys))


def test_without_stat_lines_each_vip_is_one_request(contest, run):
    for minute in HOUR:
        fetched = run(contest, minute, stat_lines=False)

    assert len(contest.asked) == 48
    assert all(len(keys) == 1 for keys in contest.asked)
    assert fetched.extra_stats == {}


def test_a_rejected_pair_costs_one_request_an_hour(contest, run, pair_rejected):
    contest.reject_pairs = pair_rejected

    for minute in HOUR:
        fetched = run(contest, minute)
        assert len(fetched.vip_lineups) == 4

    # One rejected pair, then 4 singles on each of the 12 runs; no extras at all.
    assert len(contest.asked) == 49
    assert [keys for keys in contest.asked if len(keys) == 2] == [("1000", "1001")]
    assert contest.extra_requests() == []

    contest.reject_pairs = None
    contest.asked.clear()
    run(contest, 60)
    assert sorted(len(keys) for keys in contest.asked) == [1, 2, 2, 2, 2, 2, 2, 2, 2]


def test_a_rejected_extra_pair_stops_the_extras_and_returns_the_vips_to_singles(contest, run, pair_rejected):
    contest.vip_keys = contest.vip_keys[:1]
    contest.reject_pairs = pair_rejected

    run(contest, 0)

    assert len(contest.extra_requests()) == 1
    contest.vip_keys = ["1000", "1001"]
    contest.asked.clear()
    run(contest, 15)
    assert sorted(contest.asked) == [("1000",), ("1001",)]


@pytest.mark.parametrize(
    "answer",
    [
        {"entries": []},
        {"entries": [{"entryKey": "1000", "roster": {"scorecards": []}}]},
    ],
)
def test_a_pair_answer_without_both_rosters_is_asked_for_singly(contest, run, answer):
    contest.pair_answers = answer

    fetched = run(contest, 0)

    assert sorted(lineup.entry_key for lineup in fetched.vip_lineups) == contest.vip_keys
    assert sorted(contest.asked) == [("1000",), ("1000", "1001"), ("1001",), ("1002",), ("1003",)]


def test_an_extra_failure_keeps_the_vips_and_is_not_retried_in_the_run(contest, run):
    contest.fail_keys = {"2002"}

    fetched = run(contest, 0)

    assert len(fetched.vip_lineups) == 4
    assert len(contest.extra_requests()) == 2
    assert set(fetched.extra_stats) == {"Bench Runner00", "Bench Runner01"}


def test_no_extra_request_starts_after_the_time_budget(contest, run):
    ticks = itertools.count(step=30)

    fetched = run(contest, 0, monotonic=lambda: next(ticks))

    assert len(fetched.vip_lineups) == 4
    assert contest.extra_requests() == []
    assert fetched.extra_stats == {}


def test_an_unexpected_extras_error_leaves_the_vip_data(contest, run, caplog):
    def broken() -> float:
        raise ValueError("boom")

    fetched = run(contest, 0, monotonic=broken)

    assert len(fetched.vip_lineups) == 4
    assert fetched.extra_stats == {}
    assert ("WARNING", "stat_lines extras failed contest_id=123 error=ValueError") in [
        (r.levelname, r.getMessage()) for r in caplog.records
    ]


def test_a_timed_out_pair_keeps_singles_for_15_minutes(contest, run):
    contest.fail_keys = {"1000"}
    run(contest, 0)
    contest.fail_keys = set()

    for minute, sizes in ((10, [1, 1, 1, 1]), (15, [2, 2])):
        contest.asked.clear()
        run(contest, minute)
        assert [len(keys) for keys in contest.asked[: len(sizes)]] == sizes


@pytest.mark.parametrize("status", [401, 403, 429, 503])
def test_every_error_but_a_timeout_keeps_singles_for_an_hour(contest, run, status):
    response = requests.Response()
    response.status_code = status
    contest.reject_pairs = requests.HTTPError(response=response)
    run(contest, 0)
    contest.reject_pairs = None
    contest.asked.clear()

    run(contest, 55)

    assert [len(keys) for keys in contest.asked] == [1, 1, 1, 1]


def test_a_clock_that_stepped_back_neither_cools_nor_shows_lines(contest, run, pair_rejected):
    run(contest, 60)
    contest.reject_pairs = pair_rejected
    run(contest, 65)
    contest.reject_pairs = None
    contest.asked.clear()
    contest.fail_keys = set(contest.others)

    fetched = run(contest, 0)

    assert [len(keys) for keys in contest.asked[:2]] == [2, 2]
    assert fetched.extra_stats == {}


def test_extras_turned_off_are_neither_asked_for_nor_shown(contest, run):
    run(contest, 0)
    contest.asked.clear()

    fetched = run(contest, 5, extras=False)

    assert [len(keys) for keys in contest.asked] == [2, 2]
    assert fetched.extra_stats == {}


def test_the_log_counts_requests_and_names_no_entry_or_user(contest, run, caplog):
    with caplog.at_level(logging.INFO):
        run(contest, 0)
        contest.fail_keys = {"2000"}
        run(contest, 15)

    lines = [r.getMessage() for r in caplog.records if r.name in _LOGGERS]
    assert lines == [
        (
            "lineup_requests contest_id=123 completed=false vip_requests=2 vip_asked=4 vip_returned=4 vip_failures=0 "
            "extra_requests=7 extra_asked=13 extra_returned=13 extra_failures=0 extras=refreshed extra_lines=13"
        ),
        "lineup_request_failed contest_id=123 draft_group=7 entries=2 error=Timeout",
        (
            "lineup_requests contest_id=123 completed=false vip_requests=2 vip_asked=4 vip_returned=4 vip_failures=0 "
            "extra_requests=1 extra_asked=2 extra_returned=0 extra_failures=1 extras=request_failed extra_lines=13"
        ),
    ]


def test_the_rejection_log_carries_the_contest_and_status_but_not_the_url(contest, run, pair_rejected, caplog):
    contest.reject_pairs = pair_rejected

    with caplog.at_level(logging.INFO, logger="dk_results.entry_requests"):
        run(contest, 0)

    assert [(r.levelname, r.getMessage()) for r in caplog.records if r.name == "dk_results.entry_requests"] == [
        ("WARNING", "lineup_request_failed contest_id=123 draft_group=7 entries=2 error=PairRejected:400")
    ]


def test_an_unusable_state_dir_keeps_single_requests(contest, run, state_dir):
    state_dir.write_text("not a directory", encoding="utf-8")

    fetched = run(contest, 0)

    assert [len(keys) for keys in contest.asked] == [1, 1, 1, 1]
    assert len(fetched.vip_lineups) == 4
    assert fetched.extra_stats == {}


def test_a_single_failed_vip_is_still_one_failure(contest, run, caplog):
    contest.fail_keys = {"1002"}

    with caplog.at_level(logging.INFO, logger="dk_results.vip_lineups"):
        fetched = run(contest, 0)

    assert sorted(lineup.entry_key for lineup in fetched.vip_lineups) == ["1000", "1001", "1003"]
    assert "vip_lineups_fetch contest_id=123 draft_group=7 requested=4 found=3 missing_roster=0 failures=1" in [
        r.getMessage() for r in caplog.records
    ]
