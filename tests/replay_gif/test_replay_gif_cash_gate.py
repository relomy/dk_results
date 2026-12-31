"""Only a replay with a VIP in the cash at its end is posted."""

import logging

import pytest

from dk_results.contest_replay import Replay
from tests.contest_replay.live_builders import Feed, payload
from tests.replay_gif.conftest import MINUTE, NOW, steps, vips

LATER = NOW + 30 * MINUTE


@pytest.mark.parametrize("points", [(100.0,), (130.0, 80.0), (80.0, None, 100.0)])
def test_posts_when_a_vip_finished_in_the_cash_or_level_with_the_line(world, points):
    world.results(101, NOW + MINUTE)
    world.replay(101, vips=vips(*points))

    world.run(LATER)

    assert world.files() == ["replay-101.gif"]


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"vips": vips(99.99)}, "no VIP finished in the cash"),
        ({"vips": vips(99.0, None)}, "no VIP finished in the cash"),
        ({"vips": []}, "no VIP finished in the cash"),
        ({"vips": vips(None)}, "no VIP's place against the cash line is known at the end"),
        ({"steps": steps(None)}, "no VIP's place against the cash line is known at the end"),
        # A cash line of 0 is one that has no points yet.
        ({"steps": steps(0.0)}, "no VIP's place against the cash line is known at the end"),
    ],
)
def test_skips_for_good_before_drawing(world, caplog, fields, reason):
    caplog.set_level(logging.INFO)
    world.results(101, NOW + MINUTE)
    world.replay(101, **fields)

    assert world.run(LATER) == 0
    world.replay(101)  # even if the file later says otherwise
    assert world.run(LATER + 5 * MINUTE) == 0

    assert world.runs() == []
    assert world.discord.posts == []
    assert world.saved(101) == ("skipped", reason)
    assert caplog.messages.count(f"replay_gif skipped contest_id=101; {reason}") == 1


def test_a_replay_without_its_steps_uses_up_tries_and_holds_up_no_other(world):
    world.results(101, NOW + MINUTE)
    world.results(102, NOW + 2 * MINUTE)
    world.replay(101, steps=[])
    world.replay(102)

    assert [world.run(LATER + i * MINUTE) for i in range(3)] == [1, 1, 1]

    assert world.saved(101)[0] == "gave_up"
    assert world.files() == ["replay-102.gif"]


@pytest.mark.parametrize(("cash", "posted"), [(40.0, True), (500.0, False)])
def test_judges_the_file_the_live_job_writes(world, tmp_path, cash, posted):
    feed = Feed(tmp_path / "feed")
    for i in range(3):
        feed.add(i, payload(i, cash=cash, state="completed" if i == 2 else "live"))
        feed.run()
    document = feed.live()
    Replay.model_validate(document)
    assert document["ends_final"] is True
    world.results(100, NOW + MINUTE)
    world.store.objects["results/live-replay/100.json"] = document

    world.run(LATER)

    assert world.files() == (["replay-100.gif"] if posted else [])
