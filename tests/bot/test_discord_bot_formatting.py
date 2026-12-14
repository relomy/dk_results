"""Tests for the bot's time and uptime formatting helpers."""

import datetime

import pytest

from dk_results import clock
from dk_results.bot import discord_bot

NOW = datetime.datetime(2026, 12, 14, 12, 0, 0, tzinfo=datetime.UTC)


def _local(moment: datetime.datetime) -> str:
    """``moment`` as the naive local-time string the contest DB stores."""
    return clock.wall(moment).isoformat(sep=" ")


def test_format_time_until_future():
    future = NOW + datetime.timedelta(minutes=13, seconds=30)
    past = NOW - datetime.timedelta(minutes=1)

    assert discord_bot._format_time_until(_local(future), NOW) == "⏳ 13m"
    assert discord_bot._format_time_until(_local(past), NOW) is None


def test_format_time_since_past():
    past = NOW - datetime.timedelta(hours=2, minutes=13)
    future = NOW + datetime.timedelta(minutes=1)

    assert discord_bot._format_time_since(_local(past), NOW) == "started 2h13m ago"
    assert discord_bot._format_time_since(_local(future), NOW) is None


def test_format_time_since_invalid():
    assert discord_bot._format_time_since("not-a-date", NOW) is None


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


def test_format_time_until_seconds_only():
    assert discord_bot._format_time_until(_local(NOW + datetime.timedelta(seconds=5)), NOW) == "⏳ 5s"


def test_format_time_until_days_hours():
    start = _local(NOW + datetime.timedelta(days=1, hours=2, minutes=3))
    assert discord_bot._format_time_until(start, NOW) == "⏳ 1d2h3m"


def test_format_time_until_invalid():
    assert discord_bot._format_time_until("not a date", NOW) is None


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
