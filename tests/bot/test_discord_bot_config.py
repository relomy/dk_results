"""Tests for the bot's runtime configuration and its main() entry point."""

import inspect
import logging
from pathlib import Path

import pytest
from discord.ext import commands

from dk_results.bot import discord_bot
from dk_results.persistence.contestdatabase import StandingsCashSnapshot


def test_module_main_executes(monkeypatch):
    captured = {}
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "tok")

    def fake_run(self, token):
        captured["token"] = token

    monkeypatch.setattr("discord.ext.commands.Bot.run", fake_run)

    discord_bot.main()

    assert captured["token"] == "tok"


def test_main_requires_token(monkeypatch):
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "")
    with pytest.raises(RuntimeError):
        discord_bot.main()


def test_sheet_link_requires_spreadsheet_id(make_settings):
    settings = make_settings(spreadsheet_id=None, sheet_gid_map={"NBA": 123})
    assert discord_bot._sheet_link(settings, "NBA") is None


def test_sheet_link_missing_gid(make_settings):
    settings = make_settings(spreadsheet_id="sheet", sheet_gid_map={"NBA": 123})
    assert discord_bot._sheet_link(settings, "NFL") is None


def test_sheet_link_builds_url(make_settings):
    settings = make_settings(spreadsheet_id="sheet", sheet_gid_map={"NBA": 123})
    assert discord_bot._sheet_link(settings, "NBA") == "<https://docs.google.com/spreadsheets/d/sheet/edit#gid=123>"


def test_sheet_link_none_title_gives_no_link_even_with_a_gid(make_settings):
    settings = make_settings(spreadsheet_id="sheet", sheet_gid_map={"NBA": 123})
    assert discord_bot._sheet_link(settings, None) is None


def test_configure_discord_log_file_handles_exception(monkeypatch, make_settings):
    class BoomHandler:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("boom")

    monkeypatch.setattr(discord_bot.logging, "FileHandler", BoomHandler)
    discord_bot._configure_discord_log_file(make_settings())


def test_sport_choices_uses_the_built_in_registry():
    class DummySport(discord_bot.Sport):
        name = "DummySport"

    choices = discord_bot._sport_choices()
    assert "nflshowdown" in choices
    assert "dummysport" not in choices


def test_db_path_uses_dfs_common_state(monkeypatch):
    monkeypatch.setattr(discord_bot.state, "contests_db_path", lambda: "/tmp/contests.db")
    assert discord_bot._db_path() == "/tmp/contests.db"


def test_main_runs_bot(monkeypatch):
    captured = {}
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "tok")

    def fake_run(_self, token):
        captured["token"] = token

    def fake_create_bot(settings):
        captured["settings"] = settings
        return type("Bot", (), {"run": fake_run})()

    monkeypatch.setattr(discord_bot, "create_bot", fake_create_bot)
    discord_bot.main()
    assert captured["token"] == "tok"
    assert captured["settings"].bot_token == "tok"


def _callback(bot: commands.Bot, name: str):
    command = bot.get_command(name)
    assert command is not None
    return command.callback


async def _check_outcomes(bot: commands.Bot, ctx) -> list[bool]:
    """Run every global check of the bot against ``ctx``, awaiting the async ones."""
    results = [check(ctx) for check in bot._checks]
    return [await result if inspect.isawaitable(result) else result for result in results]


@pytest.mark.asyncio
async def test_create_bot_registered_commands_use_the_injected_settings(
    monkeypatch, make_settings, ctx, make_ctx, as_context, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    monkeypatch.setattr(
        discord_bot,
        "_fetch_live_contest",
        lambda sport_cls, now: ((1, "Contest", None, None, "2000-01-01"), StandingsCashSnapshot((None, None), [])),
    )
    monkeypatch.setattr(discord_bot, "_vip_presence_for_contest", lambda _dk_id: None)
    settings = make_settings(
        spreadsheet_id="sheet",
        sheet_gid_map={"NBA": 123},
        discord_channel_id=123,
    )

    bot = discord_bot.create_bot(settings)

    ctx.channel.id = 123
    await _callback(bot, "contests")(as_context(ctx), "nba")
    assert "https://docs.google.com/spreadsheets/d/sheet/edit#gid=123" in ctx.embeds[0].description

    other = make_ctx()
    other.channel.id = 999
    assert await _check_outcomes(bot, other) == [False]

    class _StubContestDatabase:
        def __init__(self, *_args, **_kwargs):
            pass

        def close(self):
            pass

    monkeypatch.setattr(discord_bot, "ContestDatabase", _StubContestDatabase)
    monkeypatch.setattr(
        discord_bot,
        "_fetch_live_contests_with_cash_status",
        lambda _db, _sports, _now: (
            [(1, "Live NBA Contest", None, 3, "2000-01-01", "NBA")],
            {1: StandingsCashSnapshot((None, None), [])},
        ),
    )

    ctx2 = make_ctx()
    await _callback(bot, "live")(as_context(ctx2))
    assert "https://docs.google.com/spreadsheets/d/sheet/edit#gid=123" in ctx2.embeds[0].description


def test_create_bot_allows_no_mentions(make_settings):
    allowed = discord_bot.create_bot(make_settings()).allowed_mentions
    assert allowed is not None
    assert allowed.to_dict() == {"parse": []}


def test_sheet_link_for_a_sport_without_a_tab_logs_nothing(make_settings, caplog):
    with caplog.at_level(logging.DEBUG, logger="dk_results.bot.discord_bot"):
        assert discord_bot._sheet_link(make_settings(), None) is None
    assert caplog.messages == []


def test_discord_log_file_holds_info_but_not_debug_by_default(monkeypatch, tmp_path, make_settings):
    log_path = tmp_path / "discord_bot.log"
    root = logging.getLogger()
    previous_level = root.level
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    try:
        discord_bot.configure_logging()
        discord_bot._configure_discord_log_file(make_settings(discord_log_file=str(log_path)))
        discord_bot.logger.debug("debug-detail")
        discord_bot.logger.info("info-detail")
    finally:
        root.setLevel(previous_level)

    text = log_path.read_text()
    assert "info-detail" in text
    assert "debug-detail" not in text


def test_main_opens_its_log_file_inside_the_test_folder(monkeypatch, tmp_path):
    """Guard for the ``_isolated_bot_log`` fixture: ``main()`` must not reach the checkout's ``logs/``."""
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "tok")
    monkeypatch.setattr(discord_bot, "create_bot", lambda _settings: type("Bot", (), {"run": lambda *_: None})())

    discord_bot.main()

    opened = [Path(h.baseFilename) for h in discord_bot.logger.handlers if isinstance(h, logging.FileHandler)]
    assert opened
    assert all(path.is_relative_to(tmp_path) for path in opened)
