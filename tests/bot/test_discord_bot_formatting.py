"""Tests for the bot's time and uptime formatting helpers."""

import time

import pytest

from dk_results.bot import discord_bot
from tests.bot.conftest import BOT_NOW, stored


def test_format_uptime_long():
    assert discord_bot._format_uptime(90061) == "1d 1h 1m 1s"


def test_system_uptime_seconds_parses(monkeypatch):
    def fake_open(path, mode="r", *args, **kwargs):
        class DummyFile:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

            def read(self):
                return "123.45 0.00"

        return DummyFile()

    monkeypatch.setattr("builtins.open", fake_open)

    assert discord_bot._system_uptime_seconds() == pytest.approx(123.45)


@pytest.mark.parametrize("content", ["", "   \n", "not-a-number 0.00"])
def test_system_uptime_seconds_unreadable_content_is_none(monkeypatch, tmp_path, content):
    uptime = tmp_path / "uptime"
    uptime.write_text(content)
    real_open = open
    monkeypatch.setattr("builtins.open", lambda _path, *args, **kwargs: real_open(uptime, *args, **kwargs))

    assert discord_bot._system_uptime_seconds() is None


def test_system_uptime_seconds_missing_file(monkeypatch):
    def boom(*_args, **_kwargs):
        raise FileNotFoundError("nope")

    monkeypatch.setattr("builtins.open", boom)
    assert discord_bot._system_uptime_seconds() is None


def test_eastern_start_reads_a_stored_start_as_system_local_time():
    assert discord_bot._eastern_start(stored(BOT_NOW)) == BOT_NOW
    assert str(discord_bot._eastern_start(stored(BOT_NOW))) == "2026-12-14 07:00:00-05:00"


def test_eastern_start_converts_when_the_system_is_not_eastern(monkeypatch):
    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        assert str(discord_bot._eastern_start("2026-12-25 17:15:00")) == "2026-12-25 20:15:00-05:00"
    finally:
        monkeypatch.undo()
        time.tzset()


def test_eastern_start_unreadable_is_none_and_logged(caplog, monkeypatch):
    monkeypatch.setattr(discord_bot.logger, "propagate", True)
    assert discord_bot._eastern_start("not a date") is None
    assert caplog.messages == ["Unreadable contest start date: 'not a date'"]
