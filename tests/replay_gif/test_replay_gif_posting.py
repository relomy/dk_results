"""What gets posted, when, and never twice."""

import dataclasses
import datetime
import json
import logging

import pytest
import requests

from dk_results.contest_replay import run_lock
from dk_results.discord_announcements import SPORT_EMOJI
from dk_results.replay_gif.render import Renderer, RenderError
from tests.replay_gif.conftest import MINUTE, NOW, vips

LATER = NOW + 30 * MINUTE
MESSAGE = (
    "🎞️ Contest replay: 🏀 NBA — Contest 101\n"
    "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/101#/>) | "
    "📈 [Replay](<https://dash.example/my-contests/101/replay>)"
)


def warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def gave_up(reason: str) -> str:
    return f"replay_gif gave up contest_id=101 reason={reason}"


def test_posts_the_gif_once(world):
    world.results(101, NOW + MINUTE)
    world.replay(101)

    assert world.run(LATER) == 0
    assert world.run(LATER + 5 * MINUTE) == 0

    assert world.discord.posts == [(MESSAGE, "replay-101.gif", b"GIF 101", "image/gif")]
    assert world.runs() == ["101"]


@pytest.mark.parametrize("sport", SPORT_EMOJI)
def test_the_message_names_the_sport_as_other_announcements_do(world, sport):
    world.results(101, NOW + MINUTE)
    world.replay(101, sport=sport.lower())  # as the snapshot feed writes it

    world.run(LATER)

    heading = world.discord.posts[0][0].splitlines()[0]
    assert heading == f"🎞️ Contest replay: {SPORT_EMOJI[sport]} {sport} — Contest 101"


def test_waits_for_a_final_replay(world):
    world.results(101, NOW + MINUTE)
    assert world.run(LATER) == 0
    world.replay(101, ends_final=False)
    assert world.run(LATER + 5 * MINUTE) == 0
    assert world.discord.posts == []
    assert world.runs() == []

    world.replay(101)
    world.run(LATER + 10 * MINUTE)

    assert world.files() == ["replay-101.gif"]


def test_a_contest_without_a_results_message_is_left_alone(world):
    world.results(101, NOW + MINUTE, event="completed")
    world.replay(101)

    world.run(LATER)

    assert world.discord.posts == []


def test_switching_on_posts_nothing_already_announced(make_world):
    world = make_world()
    world.results(101, NOW - MINUTE)
    world.replay(101)

    world.run(NOW)
    world.run(LATER)

    assert world.discord.posts == []


def test_switching_off_and_on_starts_from_then(world):
    world.settings = dataclasses.replace(world.settings, replay_gif_enabled=False)
    world.results(101, NOW + MINUTE)
    world.replay(101)
    assert world.run(LATER) == 0
    world.settings = dataclasses.replace(world.settings, replay_gif_enabled=True)

    world.run(LATER + MINUTE)

    assert world.discord.posts == []
    assert world.runs() == []


@pytest.mark.parametrize("off", [{"replay_gif_enabled": False}, {"discord_notifications_enabled": False}])
def test_off_does_nothing(make_world, off):
    world = make_world()
    world.settings = dataclasses.replace(world.settings, **off)

    assert world.run(NOW) == 0

    assert list(world.state_dir.iterdir()) == []


def test_an_old_contest_is_never_posted_late(world, caplog):
    world.results(101, NOW + MINUTE)
    world.run(LATER)
    world.replay(101)

    world.run(NOW + datetime.timedelta(hours=7))
    world.run(NOW + datetime.timedelta(hours=7, minutes=5))

    assert world.discord.posts == []
    assert warnings(caplog) == [gave_up("too late to post; the replay is not final")]
    assert world.saved(101) == ("gave_up", "too late to post; the replay is not final")


def test_several_contests_queue_oldest_first(world):
    for dk_id, minutes in ((103, 3), (101, 1), (102, 2)):
        world.results(dk_id, NOW + minutes * MINUTE)
        world.replay(dk_id)

    world.run(LATER)

    assert world.files() == ["replay-101.gif", "replay-102.gif", "replay-103.gif"]


def test_a_second_run_does_nothing_while_one_holds_the_lock(world):
    world.results(101, NOW + MINUTE)
    world.replay(101)

    with run_lock(world.state_dir / "replay_gif"):
        assert world.run(LATER) == 0

    assert world.runs() == []


def test_nothing_to_draw_is_not_retried(world):
    world.results(101, NOW + MINUTE)
    world.replay(101, behaviour="nothing")

    assert world.run(LATER) == 0
    world.run(LATER + 5 * MINUTE)

    assert world.runs() == ["101"]
    assert world.discord.posts == []
    assert world.saved(101) == ("skipped", "nothing to draw")


@pytest.mark.parametrize(("behaviour", "reason"), [("fail", "exit 1: boom"), ("silent", "exit 0 without a GIF")])
def test_a_failing_command_is_tried_three_times(world, caplog, behaviour, reason):
    world.results(101, NOW + MINUTE)
    world.replay(101, behaviour=behaviour)

    codes = [world.run(LATER + i * MINUTE) for i in range(5)]

    assert codes == [1, 1, 1, 0, 0]
    assert world.runs() == ["101"] * 3
    assert warnings(caplog) == [gave_up(f"3 tries, the last: {reason}")]
    assert world.saved(101) == ("gave_up", f"3 tries, the last: {reason}")


def test_one_failure_holds_up_no_other(world):
    world.results(101, NOW + MINUTE)
    world.results(102, NOW + 2 * MINUTE)
    world.replay(101, behaviour="fail")
    world.replay(102)

    world.run(LATER)

    assert world.files() == ["replay-102.gif"]


def test_the_command_has_a_time_limit(world, tmp_path):
    renderer = Renderer(world.install_dir, world.settings.replay_gif_node, timeout=0.5)

    with pytest.raises(RenderError, match="no GIF after"):
        renderer.render({"contest_id": "101", "behaviour": "hang"}, tmp_path)


def test_an_unreadable_replay_is_read_again(world):
    world.results(101, NOW + MINUTE)
    world.store.objects["results/live-replay/101.json"] = RuntimeError("R2 down")
    assert world.run(LATER) == 1
    world.replay(101)

    world.run(LATER + 5 * MINUTE)

    assert world.files() == ["replay-101.gif"]


@pytest.mark.parametrize("error", [None, requests.ConnectTimeout("no route")])
def test_a_refused_send_is_tried_again(world, refused, error):
    world.results(101, NOW + MINUTE)
    world.replay(101)
    world.discord.errors = [error or refused]

    assert world.run(LATER) == 1
    world.run(LATER + 5 * MINUTE)

    assert world.files() == ["replay-101.gif"]


def test_a_send_that_may_have_arrived_is_not_repeated(world, caplog, uncertain):
    world.results(101, NOW + MINUTE)
    world.replay(101)
    world.discord.errors = [uncertain]

    world.run(LATER)
    world.run(LATER + 5 * MINUTE)

    reason = f"the send may or may not have been posted: {uncertain}"
    assert world.discord.posts == []
    assert world.runs() == ["101"]
    assert warnings(caplog) == [gave_up(reason)]
    assert world.saved(101) == ("gave_up", reason)


class Killed(BaseException):
    """The process ending in the middle of a send."""


def test_a_run_killed_during_a_send_does_not_repeat_it(world, caplog):
    world.results(101, NOW + MINUTE)
    world.replay(101)
    world.discord.errors = [Killed()]
    with pytest.raises(Killed):
        world.run(LATER)

    world.run(LATER + 5 * MINUTE)

    reason = "a send was cut off; it may or may not have been posted"
    assert world.discord.posts == []
    assert warnings(caplog) == [gave_up(reason)]
    assert world.saved(101) == ("gave_up", reason)


def test_damaged_state_posts_nothing_older(world):
    world.results(101, NOW + MINUTE)
    world.replay(101)
    world.run(LATER)
    (world.state_dir / "replay_gif" / "state.json").write_text("{")

    world.run(LATER + 5 * MINUTE)

    assert world.files() == ["replay-101.gif"]


def test_dry_run_of_one_contest_says_why_it_would_be_skipped(make_world, caplog):
    caplog.set_level(logging.INFO)
    world = make_world()
    world.replay(101, vips=vips(99.0))

    assert world.run(NOW, "--dry-run", "--contest-id", "101") == 0

    assert world.runs() == []
    assert "replay_gif dry run would skip contest_id=101; no VIP finished in the cash" in caplog.messages


def test_dry_run_draws_and_posts_and_saves_nothing(world, caplog):
    caplog.set_level(logging.INFO)
    world.results(101, NOW + MINUTE)
    world.replay(101)
    path = world.state_dir / "replay_gif" / "state.json"
    before = json.loads(path.read_text())

    assert world.run(LATER, "--dry-run") == 0

    assert world.runs() == ["101"]
    assert world.discord.posts == []
    assert json.loads(path.read_text()) == before
    assert f"replay_gif dry run would post contest_id=101 bytes=7 message={MESSAGE!r}" in caplog.messages


def test_dry_run_of_one_old_contest_while_off(make_world, caplog):
    caplog.set_level(logging.INFO)
    world = make_world()
    world.settings = dataclasses.replace(world.settings, replay_gif_enabled=False)
    world.replay(101)

    assert world.run(NOW, "--dry-run", "--contest-id", "101") == 0

    assert world.discord.posts == []
    assert f"replay_gif dry run would post contest_id=101 bytes=7 message={MESSAGE!r}" in caplog.messages


def test_a_missing_command_uses_up_no_tries(world):
    world.results(101, NOW + MINUTE)
    world.replay(101)
    script = world.install_dir / "replay-gif.mjs"
    script.rename(script.with_suffix(".away"))
    assert [world.run(LATER + i * MINUTE) for i in range(4)] == [1, 1, 1, 1]
    script.with_suffix(".away").rename(script)

    world.run(LATER + 10 * MINUTE)

    assert world.files() == ["replay-101.gif"]
