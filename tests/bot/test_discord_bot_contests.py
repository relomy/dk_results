"""Tests for the !contests command and its single live-contest lookup."""

import datetime

import discord
import pytest
from persistence.builders import insert_contest

from dk_results.bot import discord_bot
from dk_results.discord_announcements import LIVE_COLOUR
from dk_results.persistence.contestdatabase import VipCashStatus
from tests.bot.conftest import BOT_NOW, stored


@pytest.mark.asyncio
async def test_contests_requires_sport(monkeypatch, ctx, as_context, make_settings, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})

    await discord_bot.contests(make_settings(), as_context(ctx))

    assert ctx.sent == ["Pick a sport: NBA"]


@pytest.mark.asyncio
async def test_contests_unknown_sport(monkeypatch, ctx, as_context, make_settings, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})

    await discord_bot.contests(make_settings(), as_context(ctx), "nfl")

    assert ctx.sent == ["Unknown sport 'nfl'. Allowed options: NBA"]


@pytest.mark.asyncio
async def test_contests_invalid_sport_config(monkeypatch, ctx, as_context, make_settings, dummy_sport):
    NamelessSport = type("NamelessSport", (dummy_sport,), {"name": None})

    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": NamelessSport})

    await discord_bot.contests(make_settings(), as_context(ctx), "nba")
    assert ctx.sent == ["Invalid sport configuration."]


@pytest.mark.asyncio
async def test_contests_shows_the_live_card_with_cash_line_and_vip_scores(
    monkeypatch, ctx, as_context, make_settings, contest_db, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    start = BOT_NOW - datetime.timedelta(hours=1)
    insert_contest(contest_db, dk_id=1, start_date=stored(start), positions_paid=420)
    contest_db.persist_standings_cash_snapshot(1, 420, 84.5, [VipCashStatus("VipA", 88, 97.25)])
    settings = make_settings(
        dashboard_base_url="https://dashboard.example/", spreadsheet_id="sheet", sheet_gid_map={"NBA": 123}
    )

    await discord_bot.contests(settings, as_context(ctx), "nba")

    assert ctx.sent == []
    assert ctx.cards() == [
        [
            (
                "🏀 NBA",
                (
                    "[Contest](https://www.draftkings.com/contest/gamecenter/1#/)\n"
                    f"-# Started 6:00 AM ET · <t:{int(start.timestamp())}:R>\n\n"
                    "💵 Cash line **84.50** · top 420 paid\n\n"
                    "🤑 **VipA** · 97.25 (+12.75) · rank 88\n\n"
                    "📈 [Dashboard](https://dashboard.example/live/nba)"
                    " | 📊 [Sheet](https://docs.google.com/spreadsheets/d/sheet/edit#gid=123)"
                ),
            )
        ]
    ]
    assert ctx.embeds[0][0].colour == discord.Colour(LIVE_COLOUR)


@pytest.mark.asyncio
async def test_contests_no_contest_found(monkeypatch, ctx, as_context, make_settings, contest_db, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})

    await discord_bot.contests(make_settings(), as_context(ctx), "nba")

    assert ctx.sent == ["No live contest found for NBA."]
    assert ctx.embeds == []
