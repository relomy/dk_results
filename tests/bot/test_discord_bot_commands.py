"""Tests for the !health, !help, !sports, !upcoming and !sankayadead commands."""

import datetime
from types import SimpleNamespace

import discord
import pytest
from persistence.builders import insert_contest

from dk_results.bot import discord_bot
from dk_results.discord_announcements import UPCOMING_COLOUR
from tests.bot.conftest import BOT_NOW, stored

ONE_HOUR = datetime.timedelta(hours=1)


@pytest.mark.asyncio
async def test_health_reports_bot_and_host_uptime(monkeypatch, ctx, as_context):
    monkeypatch.setattr(discord_bot, "START_TIME", 0)
    monkeypatch.setattr(discord_bot, "time", SimpleNamespace(monotonic=lambda: 1000))
    monkeypatch.setattr(discord_bot, "_system_uptime_seconds", lambda: 200)

    await discord_bot.health(as_context(ctx))

    assert ctx.sent == ["alive. bot uptime: 16m 40s. host uptime: 3m 20s"]


@pytest.mark.asyncio
async def test_help_lists_commands(monkeypatch, ctx, as_context, dummy_sport, dummy_sport_two):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport, "nfl": dummy_sport_two})

    await discord_bot.help_command(as_context(ctx))

    message = ctx.sent[0]
    assert "!sankayadead" in message
    assert "!health" in message
    assert "!contests <sport>" in message
    assert all(sport in message for sport in ("NBA", "NFL"))
    assert "!live" in message
    assert "!upcoming" in message
    assert "!sports" in message


@pytest.mark.asyncio
async def test_sports_lists_supported(monkeypatch, ctx, as_context, dummy_sport, dummy_sport_two):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport, "nfl": dummy_sport_two})
    await discord_bot.sports(as_context(ctx))
    assert ctx.sent == ["Supported sports: NBA, NFL"]


@pytest.mark.asyncio
async def test_sankayadead_sends(ctx, as_context):

    await discord_bot.sankayadead(as_context(ctx))
    assert ctx.sent == ["ya man"]


@pytest.mark.asyncio
async def test_upcoming_separates_a_sport_with_no_qualifying_contest(
    monkeypatch, ctx, as_context, contest_db, dummy_sport, dummy_sport_two
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport, "nfl": dummy_sport_two})
    tonight = BOT_NOW + datetime.timedelta(hours=13, minutes=15)
    tomorrow = BOT_NOW + datetime.timedelta(days=1)
    insert_contest(contest_db, dk_id=11, name="Cheap NBA", start_date=stored(BOT_NOW + ONE_HOUR), entry_fee=1)
    insert_contest(contest_db, dk_id=10, name="NBA [Single Entry]", start_date=stored(tonight))
    insert_contest(contest_db, dk_id=21, sport="NFL", name="Cheap NFL", start_date=stored(tomorrow), entry_fee=1)

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.sent == []
    assert ctx.cards() == [
        [
            (
                "Upcoming contests",
                (
                    "**Today, Mon Dec 14**\n"
                    f"🏀 **NBA** · 8:15 PM ET · <t:{int(tonight.timestamp())}:R>\n"
                    "[NBA \\[Single Entry\\]](https://www.draftkings.com/contest/gamecenter/10#/)\n\n"
                    "**No qualifying contest yet**\n"
                    "-# Next one listed for each sport:\n"
                    "-# 🏈 NFL · Tue 7:00 AM ET · [Cheap NFL](https://www.draftkings.com/contest/gamecenter/21#/)"
                ),
            )
        ]
    ]
    assert ctx.embeds[0][0].colour == discord.Colour(UPCOMING_COLOUR)


@pytest.mark.asyncio
async def test_upcoming_says_so_when_nothing_is_upcoming(monkeypatch, ctx, as_context, contest_db, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    insert_contest(contest_db, dk_id=1, start_date=stored(BOT_NOW - ONE_HOUR))

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.sent == ["No upcoming contests."]
    assert ctx.embeds == []
