"""The one read of a completed contest's extras: what it asks for, what it shows and what limits it."""

from __future__ import annotations

import itertools
import json
import logging


def _extra_sizes(contest) -> list[int]:
    return [len(keys) for keys in contest.extra_requests()]


def _every_line(contest) -> dict[str, str]:
    return {name: f"stats of {name}" for name in contest.others.values()}


def test_a_completed_contest_is_read_once(contest, run):
    first = run(contest, 0, completed=True)

    assert first.extra_stats == _every_line(contest)
    assert _extra_sizes(contest) == [2, 2, 2, 2, 2, 2, 1]
    # VIPs are asked for as without stat lines.
    assert sorted(keys for keys in contest.asked if set(keys) <= set(contest.vip_keys)) == [
        (key,) for key in contest.vip_keys
    ]

    contest.asked.clear()
    assert run(contest, 5, completed=True).extra_stats == first.extra_stats
    assert contest.extra_requests() == []


def test_only_lines_read_after_the_game_finished_carry_over(contest, run):
    contest.statuses = {"Bench Runner00": "Final"}
    run(contest, 0)
    contest.asked.clear()
    contest.fail_keys = set(contest.others)

    fetched = run(contest, 5, completed=True)

    assert fetched.extra_stats == {"Bench Runner00": "stats of Bench Runner00"}
    assert not any("2000" in keys for keys in contest.asked)


def test_a_second_and_last_attempt_asks_only_for_what_is_missing(contest, run):
    contest.fail_keys = {"2004"}
    first = run(contest, 0, completed=True)
    assert len(first.extra_stats) == 4
    assert _extra_sizes(contest) == [2, 2, 2]

    contest.asked.clear()
    # The failed pair timed out: the second attempt waits that out.
    assert run(contest, 5, completed=True).extra_stats == first.extra_stats
    assert contest.extra_requests() == []

    contest.fail_keys = set()
    contest.asked.clear()
    assert run(contest, 20, completed=True).extra_stats == _every_line(contest)
    assert _extra_sizes(contest) == [2, 2, 2, 2, 1]


def test_two_attempts_stop_at_8_requests(make_contest, run, state_dir):
    contest = make_contest(20)
    contest.fail_keys = {"2012"}
    run(contest, 0, completed=True)
    contest.fail_keys = set()

    run(contest, 20, completed=True)

    assert len(contest.extra_requests()) == 8
    assert json.loads((state_dir / "123.json").read_text(encoding="utf-8"))["final_requests"] == 8
    contest.asked.clear()
    run(contest, 40, completed=True)
    assert contest.extra_requests() == []


def test_running_out_of_time_costs_no_attempt(contest, run):
    for minute in (0, 5):
        ticks = itertools.count(step=8)  # the 20 seconds allow two requests
        run(contest, minute, completed=True, monotonic=ticks.__next__)
    assert len(contest.extra_requests()) == 4

    assert run(contest, 10, completed=True).extra_stats == _every_line(contest)
    assert len(contest.extra_requests()) <= 8


def test_there_is_no_third_attempt(contest, run):
    contest.fail_keys = set(contest.others)
    for minute in (0, 20, 40):
        run(contest, minute, completed=True)

    assert _extra_sizes(contest) == [2, 2]


def test_a_rejected_pair_delays_the_read_without_costing_an_attempt(contest, run, pair_rejected, caplog):
    contest.reject_pairs = pair_rejected
    run(contest, 0)
    contest.reject_pairs = None
    contest.asked.clear()

    with caplog.at_level(logging.INFO, logger="dk_results.stat_lines.refresh"):
        run(contest, 30, completed=True)
    assert contest.extra_requests() == []
    assert "extras=pairs_off" in caplog.text

    assert run(contest, 60, completed=True).extra_stats == _every_line(contest)


def test_the_off_switch_covers_the_final_read(contest, run):
    run(contest, 0, completed=True)
    contest.asked.clear()

    fetched = run(contest, 5, completed=True, extras=False)

    assert fetched.extra_stats == {}
    assert contest.extra_requests() == []
