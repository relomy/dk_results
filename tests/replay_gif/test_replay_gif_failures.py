"""How each failure is counted, reported and kept from a second send."""

import dataclasses
import datetime
import logging
import os
import socket
import subprocess
import sys

import pytest
import requests
from urllib3.exceptions import MaxRetryError, NameResolutionError

from dk_results.bot.discord_rest import DiscordSendError
from dk_results.contest_replay import run_lock
from tests.replay_gif.conftest import MINUTE, NOW

LATER = NOW + 30 * MINUTE
KEY = "results/live-replay/101.json"


def warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]


def due(world, **replay) -> None:
    world.results(101, NOW + MINUTE)
    world.replay(101, **replay)


def priority_can_be_lowered() -> bool:
    """Ask in a child, so the test run keeps its own priority. Any error but a refusal fails the test."""
    probe = """
import os
try:
    os.setpriority(os.PRIO_PROCESS, 0, 19)
except PermissionError:
    print("refused")
"""
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=True)
    return done.stdout.strip() != "refused"


def test_a_damaged_replay_file_uses_up_tries(world, caplog):
    world.results(101, NOW + MINUTE)
    world.store.objects[KEY] = ValueError("bad JSON")

    codes = [world.run(LATER + i * MINUTE) for i in range(4)]

    reason = "3 tries, the last: the replay is not valid: bad JSON"
    assert codes == [1, 1, 1, 0]
    assert warnings(caplog) == [f"replay_gif gave up contest_id=101 reason={reason}"]
    assert world.saved(101) == ("gave_up", reason)


def test_a_store_outage_uses_up_no_tries_and_logs_one_traceback(world, caplog):
    world.results(101, NOW + MINUTE)
    world.store.objects[KEY] = RuntimeError("R2 down")

    codes = [world.run(LATER + i * MINUTE) for i in range(5)]

    assert codes == [1] * 5
    assert warnings(caplog) == ["replay_gif contest_id=101 could not read the replay"]
    assert world.saved(101) == ("waiting", "the replay could not be read")
    world.replay(101)
    world.run(LATER + 10 * MINUTE)
    assert world.files() == ["replay-101.gif"]


def test_a_replay_read_again_after_an_outage_is_waited_for(world):
    world.results(101, NOW + MINUTE)
    world.store.objects[KEY] = RuntimeError("R2 down")
    world.run(LATER)
    del world.store.objects[KEY]

    world.run(LATER + 5 * MINUTE)

    assert world.saved(101) == ("waiting", "the replay is not final")


def refused_connection() -> requests.ConnectionError:
    """What `requests` really raises when nothing listens."""
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{taken.getsockname()[1]}"
        with pytest.raises(requests.ConnectionError) as raised:
            requests.post(url, timeout=5)
    return raised.value


def failed_lookup() -> requests.ConnectionError:
    cause = NameResolutionError("discord.com", None, socket.gaierror("no such host"))  # ty: ignore[invalid-argument-type]
    return requests.ConnectionError(MaxRetryError(None, "/", cause))  # ty: ignore[invalid-argument-type]


@pytest.mark.parametrize("error", [refused_connection, failed_lookup])
def test_a_send_that_never_connected_is_tried_again(world, error):
    due(world)
    world.discord.errors = [error()]

    assert world.run(LATER) == 1
    world.run(LATER + 5 * MINUTE)

    assert world.files() == ["replay-101.gif"]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (ValueError("too long"), "the message was not sent: too long"),
        (DiscordSendError(413, "too large"), "Discord message post failed (status=413): too large"),
    ],
)
def test_a_send_that_can_never_work_is_given_up_at_once(world, caplog, error, reason):
    due(world)
    world.discord.errors = [error]

    world.run(LATER)
    world.run(LATER + 5 * MINUTE)

    assert world.runs() == ["101"]
    assert world.discord.posts == []
    assert warnings(caplog) == [f"replay_gif gave up contest_id=101 reason={reason}"]
    assert world.saved(101) == ("gave_up", reason)


def test_the_try_is_saved_before_the_command_runs(world):
    due(world)

    world.run(LATER)

    assert world.seen()["attempts"] == 1


def test_the_command_is_run_through_nice(world, monkeypatch):
    due(world)
    commands = []
    run = subprocess.run

    def recording_run(command, **options):
        commands.append(command)
        return run(command, **options)

    monkeypatch.setattr(subprocess, "run", recording_run)

    world.run(LATER)

    script = str(world.install_dir / "replay-gif.mjs")
    assert [command[:5] for command in commands] == [["nice", "-n", "19", sys.executable, script]]


def test_the_command_runs_at_the_lowest_priority(world):
    # GitHub CI must be able to lower priority, so a refusal there fails below instead of skipping.
    if os.environ.get("GITHUB_ACTIONS") != "true" and not priority_can_be_lowered():
        pytest.skip("this machine refuses to lower a process's priority (setpriority: not permitted)")
    due(world)

    world.run(LATER)

    assert world.seen()["nice"] >= 19


def test_results_older_than_a_week_are_not_read(world, caplog):
    due(world)

    assert world.run(NOW + datetime.timedelta(days=8)) == 0

    assert warnings(caplog) == []
    assert world.saved(101) is None


def test_switching_off_leaves_the_state_of_a_run_in_progress(world):
    path = world.state_dir / "replay_gif" / "state.json"
    world.settings = dataclasses.replace(world.settings, replay_gif_enabled=False)

    with run_lock(path.parent):
        assert world.run(LATER) == 0
        assert path.exists()
    world.run(LATER)

    assert not path.exists()


def test_dry_run_says_what_it_would_give_up(world, caplog):
    due(world)

    world.run(NOW + datetime.timedelta(hours=7), "--dry-run")

    assert warnings(caplog) == [
        "replay_gif would give up contest_id=101 reason=too late to post; the replay is not final"
    ]
    assert world.saved(101) is None


def test_dry_run_before_posting_was_ever_on_looks_back_six_hours(make_world, caplog):
    caplog.set_level(logging.INFO)
    world = make_world()
    for dk_id, hours in ((101, 5), (102, 7)):
        world.results(dk_id, NOW - datetime.timedelta(hours=hours))
        world.replay(dk_id)

    assert world.run(NOW, "--dry-run") == 0

    assert world.runs() == ["101"]
    assert warnings(caplog) == []
    assert not (world.state_dir / "replay_gif" / "state.json").exists()


def test_a_contest_id_needs_a_dry_run(world):
    with pytest.raises(SystemExit) as exited:
        world.run(LATER, "--contest-id", "101")

    assert exited.value.code == 2
    assert world.runs() == []


def test_a_contest_id_without_a_final_replay_is_reported(world, caplog):
    assert world.run(LATER, "--dry-run", "--contest-id", "101") == 1

    errors = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert errors == ["replay_gif dry run: contest 101 has no final replay"]
