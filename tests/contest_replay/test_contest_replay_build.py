"""What a replay says, built from synthetic stored snapshots."""

from __future__ import annotations

import datetime

import pytest

from tests.contest_replay.replay_builders import FIVE, NOW, START, MemoryStore, iso, run, slots, sport, vip

LINEUP = (("CPT", "qb"), ("FLEX", "rb"))


def _store(margins, *, lineups=None, scores=None, cash=50.0, final=True, sport_key="nflshowdown"):
    """A store of one contest: VIP ``a``'s margin over a flat cash line at each step, the last one completed."""
    store = MemoryStore()
    for i, margin in enumerate(margins):
        last = final and i == len(margins) - 1
        row = vip("a", cash + margin, slots(*(lineups[i] if lineups else LINEUP)))
        payload = sport(
            cash=cash,
            vips=[row],
            points=scores[i] if scores else None,
            state="completed" if last else "live",
        )
        store.add_snapshot(START + i * FIVE, {sport_key: payload})
    return store


def _replay(store):
    report = run(store)
    assert report.failed == []
    return store.objects["results/replay/100.json"]


def test_a_crossing_that_holds_three_steps_is_a_turning_point() -> None:
    scores = [{"qb": 0}, {"qb": 0}, {"qb": 8}, {"qb": 8}, {"qb": 8}, {"qb": 8}]

    replay = _replay(_store([-5, -5, 7, 6, 6, 6], scores=scores))

    assert replay["vips"][0]["turning_points"] == [
        {
            "step": 2,
            "kind": "into_cash",
            "margin": 7.0,
            "player": {
                "player_key": "qb",
                "name": "Ada Quill",
                "gained": 8.0,
                "rostered": True,
                "ownership_pct": 40.0,
            },
        }
    ]


def test_a_crossing_that_does_not_hold_is_not_one() -> None:
    replay = _replay(_store([-5, 1, -5, -5, -5, -5]))

    assert replay["vips"][0]["turning_points"] == []


@pytest.mark.parametrize(("final", "kinds"), [(True, ["into_cash"]), (False, [])])
def test_a_crossing_with_fewer_than_three_steps_after_it_counts_only_at_a_contests_end(final, kinds) -> None:
    store = _store([-5, -5, -5, 1], final=final)

    run(store, now=NOW + datetime.timedelta(days=3))

    points = store.objects["results/replay/100.json"]["vips"][0]["turning_points"]
    assert [point["kind"] for point in points] == kinds


def test_at_most_seven_turning_points_at_least_four_steps_apart() -> None:
    """The margin gains 20 points at every one of 40 steps."""
    replay = _replay(_store([20 * i for i in range(40)]))

    assert [point["step"] for point in replay["vips"][0]["turning_points"]] == [1, 5, 9, 13, 17, 21, 25]


def test_a_loss_before_any_lineup_is_known_names_no_player() -> None:
    store = MemoryStore()
    for i, (points, scored) in enumerate(((70, 0), (55, 20))):
        payload = sport(vips=[vip("a", points, [])], points={"qb": scored}, state="completed" if i else "live")
        store.add_snapshot(START + i * FIVE, {"nflshowdown": payload})

    (point,) = _replay(store)["vips"][0]["turning_points"]

    assert (point["kind"], point["player"]) == ("loss", None)


@pytest.mark.parametrize(
    ("minutes", "gaps"),
    [
        ([0, 5, 10, 15, 20], [False, False]),
        ([0, 30, 35, 40, 45], [False, True]),
    ],
)
def test_a_gap_is_judged_against_the_previous_stored_snapshot_even_a_held_back_one(minutes, gaps) -> None:
    """Live, then three completed snapshots without a cash line, then a full one."""
    store = MemoryStore()
    for i, offset in enumerate(minutes):
        payload = sport(cash=None if 0 < i < 4 else 50.0, state="completed" if i else "live")
        store.add_snapshot(START + datetime.timedelta(minutes=offset), {"nflshowdown": payload})

    assert [step["gap_before"] for step in _replay(store)["steps"]] == gaps


def test_crossings_are_kept_ahead_of_larger_changes_when_there_are_too_many_to_publish() -> None:
    """Five VIPs cross the cash line by a little; forty others gain a lot, seven times each."""
    store = MemoryStore()
    for i in range(500):
        rows = [vip(f"small{n}", 40 if i < 10 + n * 2 else 52, slots(*LINEUP)) for n in range(5)]
        rows += [
            vip(f"big{n}", 100 + 40 * sum(i >= 20 + n + jump * 65 for jump in range(7)), slots(*LINEUP))
            for n in range(40)
        ]
        payload = sport(vips=rows, state="completed" if i == 499 else "live")
        store.add_snapshot(START + i * FIVE, {"nflshowdown": payload})

    replay = _replay(store)

    small = [entry for entry in replay["vips"] if entry["entry_key"].startswith("small")]
    assert [[point["kind"] for point in entry["turning_points"]] for entry in small] == [["into_cash"]] * 5


def test_a_fall_names_the_unrostered_player_with_the_largest_gain_times_ownership() -> None:
    scores = [{}, {"wr": 9, "te": 20, "rb": 30}]

    replay = _replay(_store([20, 5], scores=scores))

    (point,) = replay["vips"][0]["turning_points"]
    assert (point["kind"], point["margin"]) == ("loss", 5.0)
    assert point["player"] == {
        "player_key": "wr",
        "name": "Cy Wren",
        "gained": 9.0,
        "rostered": False,
        "ownership_pct": 30.0,
    }
    assert "wr" not in replay["players"]


def test_the_captain_multiplier_picks_the_player_but_gained_leaves_it_out() -> None:
    replay = _replay(_store([1, 30], scores=[{}, {"qb": 8, "rb": 11}]))

    (point,) = replay["vips"][0]["turning_points"]
    assert (point["player"]["player_key"], point["player"]["gained"]) == ("qb", 8.0)
    assert [(s["slot"], s["multiplier"]) for s in replay["vips"][0]["lineups"][0]["slots"]] == [
        ("CPT", 1.5),
        ("FLEX", 1),
    ]
    assert replay["players"]["qb"]["points"] == [0.0, 8.0]


def test_a_hidden_slot_has_no_player_until_it_is_revealed() -> None:
    hidden = (("CPT", "qb"), ("FLEX", None))

    replay = _replay(_store([0, 0, 0], lineups=[hidden, LINEUP, LINEUP]))

    assert replay["vips"][0]["lineups"] == [
        {
            "from_step": 0,
            "slots": [
                {"slot": "CPT", "player_key": "qb", "multiplier": 1.5},
                {"slot": "FLEX", "player_key": None, "multiplier": 1},
            ],
        },
        {
            "from_step": 1,
            "slots": [
                {"slot": "CPT", "player_key": "qb", "multiplier": 1.5},
                {"slot": "FLEX", "player_key": "rb", "multiplier": 1},
            ],
        },
    ]
    assert sorted(replay["players"]) == ["qb", "rb"]


def test_a_late_swap_adds_a_lineup_and_keeps_both_players() -> None:
    swapped = (("CPT", "qb"), ("FLEX", "te"))

    replay = _replay(_store([0, 0, 0], lineups=[LINEUP, LINEUP, swapped]))

    assert [
        (lineup["from_step"], [(slot["slot"], slot["player_key"]) for slot in lineup["slots"]])
        for lineup in replay["vips"][0]["lineups"]
    ] == [(0, [("CPT", "qb"), ("FLEX", "rb")]), (2, [("CPT", "qb"), ("FLEX", "te")])]
    assert sorted(replay["players"]) == ["qb", "rb", "te"]


def test_the_player_arrays_carry_status_and_game_start() -> None:
    replay = _replay(_store([0, 0]))

    assert replay["players"]["qb"]["status"] == ["live", "final"]
    assert replay["players"]["qb"]["game_start"] == iso(START)
    assert (replay["ends_final"], replay["completed_at"]) == (True, "2026-12-13T22:00:00Z")


def test_a_gap_is_marked_and_no_step_is_invented() -> None:
    store = MemoryStore()
    offsets = [0, 5, 25, 30]
    for i, minutes in enumerate(offsets):
        payload = sport(vips=[vip("a", 50, slots(*LINEUP))], state="completed" if i == 3 else "live")
        store.add_snapshot(START + datetime.timedelta(minutes=minutes), {"nflshowdown": payload})

    replay = _replay(store)

    assert [step["gap_before"] for step in replay["steps"]] == [False, False, True, False]
    assert [step["at"] for step in replay["steps"]] == [iso(START + datetime.timedelta(minutes=m)) for m in offsets]


def _long_store():
    """500 snapshots with eight hours missing before the 302nd; the VIP crosses into the cash at the 124th."""
    store = MemoryStore()
    moments = [START + i * FIVE for i in range(301)] + [
        START + datetime.timedelta(hours=8) + i * FIVE for i in range(301, 500)
    ]
    for i, at in enumerate(moments):
        row = vip("a", 40 if i < 123 else 70, slots(*LINEUP))
        store.add_snapshot(at, {"nflshowdown": sport(vips=[row], state="completed" if i == 499 else "live")})
    return store, [iso(moment) for moment in moments]


def test_more_than_200_steps_are_thinned_keeping_the_ends_the_gap_and_the_crossing() -> None:
    store, moments = _long_store()

    replay = _replay(store)

    at = [step["at"] for step in replay["steps"]]
    assert len(at) == 200
    assert {moments[0], moments[123], moments[300], moments[301], moments[499]} <= set(at)
    assert [step["at"] for step in replay["steps"] if step["gap_before"]] == [moments[301]]
    (point,) = replay["vips"][0]["turning_points"]
    assert at[point["step"]] == moments[123]
    assert len(replay["vips"][0]["points"]) == len(replay["players"]["qb"]["points"]) == 200


def test_figures_stored_as_text_are_read_as_numbers() -> None:
    """Older snapshots carry a VIP's rank and points as strings."""
    store = MemoryStore()
    row = vip("a", 60, slots(*LINEUP)) | {"rank": "72", "points": "60.5"}
    store.add_snapshot(START, {"nflshowdown": sport(vips=[row], state="completed")})

    (entry,) = _replay(store)["vips"]

    assert (entry["rank"], entry["points"]) == ([72], [60.5])


def test_a_completed_snapshot_without_a_cash_line_waits_for_a_full_one() -> None:
    store = MemoryStore()
    for i, cash in enumerate((None, 50.0)):
        row = vip("a", 60 + i, slots(*LINEUP))
        payload = sport(cash=cash, vips=[row], state="completed")
        store.add_snapshot(START + i * FIVE, {"nflshowdown": payload})

    replay = _replay(store)

    assert ([step["cash_points"] for step in replay["steps"]], replay["ends_final"]) == ([50.0], True)


def test_a_partial_completed_snapshot_is_used_when_no_full_one_follows() -> None:
    store = MemoryStore()
    for i, state in enumerate(("live", "completed")):
        payload = sport(cash=50.0 if state == "live" else None, vips=[vip("a", 60, slots(*LINEUP))], state=state)
        store.add_snapshot(START + i * FIVE, {"nflshowdown": payload})

    replay = _replay(store)

    assert ([step["cash_points"] for step in replay["steps"]], replay["ends_final"]) == ([50.0, None], True)


def test_many_vips_drop_the_smallest_changes_to_stay_within_200_steps() -> None:
    store = MemoryStore()
    for i in range(500):
        rows = [
            vip(str(n), 100 + 20 * sum(i >= 10 + n + jump * 65 for jump in range(7)), slots(*LINEUP)) for n in range(40)
        ]
        payload = sport(vips=rows, state="completed" if i == 499 else "live")
        store.add_snapshot(START + i * FIVE, {"nflshowdown": payload})

    replay = _replay(store)

    assert len(replay["steps"]) == 200
    assert sum(len(entry["turning_points"]) for entry in replay["vips"]) == 198
