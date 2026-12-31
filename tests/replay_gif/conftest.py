"""A contest DB with results messages, a replay store, a fake Discord and a fake GIF command."""

import datetime
import json
import sqlite3
import sys
from pathlib import Path

import pytest
import requests

from dk_results.bot.discord_rest import DiscordSendError
from dk_results.cli import replay_gif
from dk_results.config import RuntimeSettings
from dk_results.persistence.notification_store import NotificationStore
from tests.clock_lock import fixed_clock

NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)
MINUTE = datetime.timedelta(minutes=1)
CASH_LINE = 100.0


def vips(*points: float | None) -> list[dict]:
    """Replay VIPs that end on ``points``, the cash line being `CASH_LINE`."""
    return [
        {
            "entry_key": f"e{i}",
            "name": f"vip_{i}",
            "points": [value],
            "rank": [i + 1],
            "lineups": [],
            "turning_points": [],
        }
        for i, value in enumerate(points)
    ]


def steps(cash_points: float | None = CASH_LINE) -> list[dict]:
    return [{"at": "2026-12-14T03:00:00Z", "cash_points": cash_points, "gap_before": False}]


# Run by the Python that runs the tests, standing in for `node replay-gif.mjs`. It does what the replay's
# "behaviour" says and notes every run beside itself.
FAKE_COMMAND = """
import json, os, pathlib, sys, time
source, output = map(pathlib.Path, sys.argv[1:])
replay = json.loads(source.read_text())
here = pathlib.Path(__file__)
with open(here.with_name("runs.txt"), "a") as runs:
    runs.write(replay["contest_id"] + "\\n")
saved = here.parent.parent / "state" / "replay_gif" / "state.json"
if saved.exists():
    contest = json.loads(saved.read_text())["contests"].get(replay["contest_id"], {})
    nice = os.getpriority(os.PRIO_PROCESS, 0)
    here.with_name("seen.json").write_text(json.dumps({"nice": nice, "attempts": contest.get("attempts")}))
behaviour = replay.get("behaviour", "ok")
if behaviour == "nothing":
    raise SystemExit(3)
if behaviour == "fail":
    print("boom", file=sys.stderr)
    raise SystemExit(1)
if behaviour == "hang":
    time.sleep(30)
if behaviour != "silent":
    output.write_bytes(b"GIF " + replay["contest_id"].encode())
"""


class FakeStore:
    def __init__(self) -> None:
        self.objects: dict[str, dict] = {}

    def get_json(self, key):
        value = self.objects.get(key)
        if isinstance(value, Exception):
            raise value
        return value

    def put_json(self, key, body, content_type="application/json"):
        raise AssertionError("the GIF job never writes to the store")


class FakeDiscord:
    """Records each file posted; ``errors`` are raised first, one per post."""

    def __init__(self) -> None:
        self.posts: list[tuple[str, str, bytes, str]] = []
        self.errors: list[BaseException] = []

    def post_file(self, message, filename, content, content_type):
        if self.errors:
            raise self.errors.pop(0)
        self.posts.append((message, filename, content, content_type))


class World:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("DFS_STATE_DIR", str(root / "state"))
        self.state_dir = root / "state"
        self.install_dir = root / "install"
        self.state_dir.mkdir()
        self.install_dir.mkdir()
        (self.install_dir / "replay-gif.mjs").write_text(FAKE_COMMAND)
        self.store = FakeStore()
        self.discord = FakeDiscord()
        self.settings = RuntimeSettings(
            spreadsheet_id=None,
            dfs_state_dir=str(self.state_dir),
            sheet_gids_file="sheet_gids.yaml",
            sheet_gid_map={},
            discord_notifications_enabled=True,
            contest_warning_minutes=25,
            warning_schedule_file="contest_warning_schedules.yaml",
            warning_schedules={"default": [25]},
            default_warning_schedule=[25],
            dashboard_base_url="https://dash.example/",
            bot_token="token",
            discord_log_file=None,
            discord_channel_id=1,
            replay_gif_enabled=True,
            replay_gif_dir=str(self.install_dir),
            replay_gif_node=sys.executable,
        )

    def results(self, dk_id: int, at: datetime.datetime, event: str = "soft_finish:abc") -> None:
        conn = sqlite3.connect(self.state_dir / "contests.db")
        NotificationStore(conn).record_notification(dk_id, event, at)
        conn.close()

    def replay(self, dk_id: int, **fields) -> None:
        self.store.objects[f"results/live-replay/{dk_id}.json"] = {
            "contest_id": str(dk_id),
            "sport": "nba",
            "contest_name": f"Contest {dk_id}",
            "ends_final": True,
            "steps": steps(),
            "vips": vips(120.5),
            **fields,
        }

    def saved(self, dk_id: int) -> tuple[str, str] | None:
        """The contest's saved (status, reason)."""
        body = json.loads((self.state_dir / "replay_gif" / "state.json").read_text())
        contest = body["contests"].get(str(dk_id))
        return None if contest is None else (contest["status"], contest["reason"])

    def seen(self) -> dict[str, int]:
        """What the command last saw: its own niceness and the saved count of tries."""
        return json.loads((self.install_dir / "seen.json").read_text())

    def run(self, now: datetime.datetime = NOW, *argv: str) -> int:
        with fixed_clock(now):
            return replay_gif.main(
                list(argv),
                settings=self.settings,
                store=self.store,
                sender=self.discord,
            )

    def runs(self) -> list[str]:
        path = self.install_dir / "runs.txt"
        return path.read_text().split() if path.exists() else []

    def files(self) -> list[str]:
        return [filename for _, filename, _, _ in self.discord.posts]


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    """Posting is on since ``NOW``."""
    built = World(tmp_path, monkeypatch)
    assert built.run(NOW) == 0
    return built


@pytest.fixture
def make_world(tmp_path, monkeypatch):
    """A world where posting was never on."""
    return lambda: World(tmp_path, monkeypatch)


@pytest.fixture
def refused() -> DiscordSendError:
    return DiscordSendError(403, "Missing Access")


@pytest.fixture(params=["redirect", "server error", "read timeout", "connection lost"])
def uncertain(request) -> Exception:
    """A send that may or may not have arrived."""
    return {
        "redirect": DiscordSendError(302, "moved"),
        "server error": DiscordSendError(502, "bad gateway"),
        "read timeout": requests.ReadTimeout("slow"),
        "connection lost": requests.ConnectionError("reset"),
    }[request.param]
