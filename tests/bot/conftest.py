"""Fixtures for the bot tests.

discord_bot commands: a recording Context, RuntimeSettings and dummy sports.
DiscordRest: a scripted HTTP post and a recording sleep.
"""

import dataclasses
import datetime
import logging
import os
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import discord
import pytest
from discord.ext import commands

from dk_results import clock
from dk_results.bot import discord_bot
from dk_results.config import RuntimeSettings
from dk_results.domain.sport import Sport
from dk_results.persistence.contestdatabase import ContestDatabase
from tests.clock_lock import fixed_clock

os.environ.setdefault("DFS_STATE_DIR", "/tmp")

# Bound here because a test may replace ``logging.FileHandler``.
_FileHandler = logging.FileHandler


class FakeCtx:
    def __init__(self):
        self.sent: list[str] = []
        self.embeds: list[discord.Embed] = []
        self.channel = types.SimpleNamespace(id=None)

    async def send(self, message: str | None = None, *, embed: discord.Embed | None = None):
        if message is not None:
            self.sent.append(message)
        if embed is not None:
            self.embeds.append(embed)

    def cards(self) -> list[tuple[str | None, str | None]]:
        """Each message's embed, as (title, description)."""
        return [(embed.title, embed.description) for embed in self.embeds]


class DummySport(Sport):
    name = "NBA"
    sheet_name = "NBA"
    sheet_min_entry_fee = 5
    keyword = "%"


class DummySportTwo(Sport):
    name = "NFL"
    sheet_min_entry_fee = 5
    keyword = "%"


@pytest.fixture
def ctx() -> FakeCtx:
    """A command Context that records what it sends."""
    return FakeCtx()


@pytest.fixture
def make_ctx() -> type[FakeCtx]:
    """``make_ctx()``: another Context, for a test that needs more than one."""
    return FakeCtx


@pytest.fixture
def as_context() -> Callable[[FakeCtx], commands.Context]:
    """``as_context(ctx)``: the fake, typed as the Context the bot's commands take."""

    def convert(ctx: FakeCtx) -> commands.Context:
        return cast(commands.Context, ctx)

    return convert


@pytest.fixture
def make_settings() -> Callable[..., RuntimeSettings]:
    def build(**overrides: object) -> RuntimeSettings:
        """RuntimeSettings with nothing configured, then ``overrides`` applied."""
        base = RuntimeSettings(
            spreadsheet_id=None,
            dfs_state_dir=None,
            sheet_gids_file="sheet_gids.yaml",
            sheet_gid_map={},
            discord_notifications_enabled=True,
            contest_warning_minutes=25,
            warning_schedule_file="contest_warning_schedules.yaml",
            warning_schedules={"default": [25]},
            default_warning_schedule=[25],
            dashboard_base_url=None,
            bot_token=None,
            discord_log_file=None,
            discord_channel_id=None,
        )
        return dataclasses.replace(base, **overrides)

    return build


class FakeResponse:
    """The parts of a `requests.Response` that `DiscordRest` reads."""

    def __init__(self, status_code: int, body: Any = None, text: str = "") -> None:
        self.status_code = status_code
        self._body = body
        self.text = text

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("no JSON body")
        return self._body


class FakePost:
    """Records each request and answers from a script; the last response repeats."""

    def __init__(self, *responses: FakeResponse | Exception) -> None:
        self.responses = list(responses) or [FakeResponse(200)]
        self.requests: list[dict[str, Any]] = []

    def __call__(
        self, url: str, *, headers: dict[str, str], timeout: float, json: dict[str, Any] | None = None
    ) -> FakeResponse:
        # A delete sends no body, so its request has no "json".
        body = {} if json is None else {"json": json}
        self.requests.append({"url": url, **body, "headers": headers, "timeout": timeout})
        response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(response, Exception):
            raise response
        return response


@pytest.fixture
def make_post() -> type[FakePost]:
    """``make_post(*responses)``: a fake HTTP post, patch or delete answering with ``responses`` in order."""
    return FakePost


@pytest.fixture
def make_response() -> type[FakeResponse]:
    """``make_response(status_code, body=None, text="")``: one scripted HTTP response."""
    return FakeResponse


@pytest.fixture
def sleeps() -> list[float]:
    """Every delay a `DiscordRest` under test asked to sleep for."""
    return []


@pytest.fixture
def dummy_sport() -> type[Sport]:
    return DummySport


@pytest.fixture
def dummy_sport_two() -> type[Sport]:
    return DummySportTwo


BOT_NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)
"""7:00 AM ET on Mon Dec 14."""


def stored(moment: datetime.datetime) -> str:
    """``moment`` as the naive local-time string the contest DB stores."""
    return clock.local_stamp(moment)


@pytest.fixture
def contest_db(monkeypatch, tmp_path) -> Iterator[ContestDatabase]:
    """A contest DB on disk that the bot's commands read."""
    path = str(tmp_path / "contests.db")
    monkeypatch.setattr(discord_bot, "_db_path", lambda: path)
    db = ContestDatabase(path)
    db.ensure_schema()
    yield db
    db.close()


@pytest.fixture(autouse=True)
def _frozen_clock():
    """Every command handler reads the clock once; a test that cares about the time nests its own ``fixed_clock``."""
    with fixed_clock(BOT_NOW):
        yield


@pytest.fixture(autouse=True)
def _isolated_bot_log(monkeypatch, tmp_path) -> Iterator[None]:
    """``main()`` logs under ``tmp_path``; the bot logger is put back, and a log file outside it fails the test."""
    monkeypatch.setenv("DISCORD_LOG_FILE", str(tmp_path / "discord_bot.log"))
    logger = discord_bot.logger
    handlers, propagate = list(logger.handlers), logger.propagate
    yield
    added = [handler for handler in logger.handlers if handler not in handlers]
    for handler in added:
        logger.removeHandler(handler)
        handler.close()
    logger.propagate = propagate
    outside = [
        handler.baseFilename
        for handler in added
        if isinstance(handler, _FileHandler) and not Path(handler.baseFilename).is_relative_to(tmp_path)
    ]
    assert not outside, f"bot log opened outside the test's folder: {outside}"
