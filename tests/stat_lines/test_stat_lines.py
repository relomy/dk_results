"""The extras' stat lines: where they show, how long they last and what is saved."""

from __future__ import annotations

import json

import pytest

from dk_results.services.snapshot_v3.sections import build_players
from dk_results.vip_lineups import scorecard_facts_by_draftable_id, scorecard_facts_by_name


def _pool(fetched):
    rows = build_players(
        fetched.standings,
        scorecard_facts=scorecard_facts_by_draftable_id(fetched.vip_lineups),
        scorecard_facts_by_name=scorecard_facts_by_name(fetched.vip_lineups),
        extra_stats=fetched.extra_stats,
    )
    return {row["name"]: row for row in rows}


def test_extras_give_only_a_stat_line_and_only_where_the_vips_give_none(contest, run):
    fetched = run(contest, 0)
    pool = _pool(fetched)

    assert pool["Held Passer"]["stats_text"] == "1 PaTD"
    assert pool["Bench Runner00"]["stats_text"] == "stats of Bench Runner00"
    assert pool["Bench Runner00"] == {
        "name": "Bench Runner00",
        "team": "NE",
        "position": "RB",
        "roster_positions": ["RB"],
        "salary": 5000,
        "ownership_pct": 5.0,
        "fantasy_points": 3.0,
        "value": 0.6,
        "game_status": "In Progress",
        "stats_text": "stats of Bench Runner00",
    }
    assert "Held Passer" not in fetched.extra_stats


def test_lines_are_kept_between_refreshes_and_expire_without_one(contest, run):
    first = run(contest, 0).extra_stats
    assert len(first) == 13

    contest.asked.clear()
    assert run(contest, 5).extra_stats == first
    assert contest.extra_requests() == []

    contest.fail_keys = set(contest.others)
    assert run(contest, 15).extra_stats == first
    assert run(contest, 30).extra_stats == {}


def test_only_players_owned_at_least_1_percent_are_covered(contest, run):
    contest.owned = {"Bench Runner00": 0.99, "Bench Runner01": 1.0}

    fetched = run(contest, 0)

    assert "Bench Runner00" not in fetched.extra_stats
    assert "Bench Runner01" in fetched.extra_stats


def test_the_cap_keeps_the_most_owned_players(make_contest, run):
    contest = make_contest(20)
    contest.owned = {player: 2.0 + i for i, player in enumerate(contest.others.values())}

    fetched = run(contest, 0)

    assert sum(len(keys) for keys in contest.extra_requests()) == 14
    assert set(fetched.extra_stats) == {f"Bench Runner{i:02d}" for i in range(6, 20)}


def test_the_saved_state_holds_player_lines_and_no_entry_or_user(contest, run, state_dir):
    run(contest, 0)

    saved = (state_dir / "123.json").read_text(encoding="utf-8")
    assert "rando" not in saved
    assert "user-" not in saved
    assert not any(key in saved for key in contest.others)
    assert sorted(json.loads(saved)) == [
        "extras_tried_at",
        "final_attempts",
        "final_done",
        "final_requests",
        "lines",
        "pairs_rejected_at",
        "pairs_timed_out_at",
        "version",
    ]


_INFINITE_COUNT = (
    '{"version": 1, "pairs_rejected_at": null, "pairs_timed_out_at": null, "extras_tried_at": null,'
    ' "lines": {}, "final_attempts": Infinity, "final_requests": 0, "final_done": false}'
)


@pytest.mark.parametrize("saved", ["{", _INFINITE_COUNT])
def test_an_unreadable_state_file_starts_fresh(contest, run, state_dir, saved):
    state_dir.mkdir()
    (state_dir / "123.json").write_text(saved, encoding="utf-8")

    assert len(run(contest, 0).extra_stats) == 13


def test_a_line_read_after_the_game_finished_outlives_a_rejected_pair(contest, run, pair_rejected):
    contest.statuses = {"Bench Runner00": "Final"}
    run(contest, 0)
    contest.reject_pairs = pair_rejected

    fetched = run(contest, 45)

    assert fetched.extra_stats == {"Bench Runner00": "stats of Bench Runner00"}
