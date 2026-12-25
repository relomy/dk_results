"""Tests for the !live command: one card per contest, VIP scores and VIP presence."""

import datetime

import pytest
from persistence.builders import insert_contest

from dk_results.bot import discord_bot
from dk_results.persistence.contestdatabase import VipCashStatus
from tests.bot.conftest import BOT_NOW, stored

START = BOT_NOW - datetime.timedelta(hours=2)
STARTED = f"-# Started 5:00 AM ET · <t:{int(START.timestamp())}:R>"


def _link(dk_id: int, name: str = "Contest") -> str:
    return f"[{name}](https://www.draftkings.com/contest/gamecenter/{dk_id}#/)"


@pytest.fixture
def two_sports(monkeypatch, dummy_sport, dummy_sport_two):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport, "nfl": dummy_sport_two})


@pytest.mark.usefixtures("two_sports")
@pytest.mark.asyncio
async def test_live_sends_one_card_per_contest_with_vip_presence(ctx, as_context, make_settings, contest_db):
    insert_contest(contest_db, dk_id=1, start_date=stored(START))
    insert_contest(contest_db, dk_id=2, sport="NFL", start_date=stored(START))
    store = discord_bot.NotificationStore(contest_db.conn)
    store.upsert_presence(1, "present", BOT_NOW)
    store.upsert_presence(2, "absent", BOT_NOW)

    await discord_bot.live(make_settings(), as_context(ctx))

    assert ctx.sent == []
    assert ctx.cards() == [
        [
            ("🏀 NBA", f"{_link(1)}\n{STARTED}\n\n⭐ VIP entered, no scores yet"),
            ("🏈 NFL", f"{_link(2)}\n{STARTED}\n\n⭐ No VIP entered"),
        ]
    ]


@pytest.mark.usefixtures("two_sports")
@pytest.mark.asyncio
async def test_live_follows_each_standings_poll(ctx, as_context, make_settings, contest_db):
    insert_contest(contest_db, dk_id=1, start_date=stored(START), positions_paid=10)
    # A real verdict, to prove presence is left out once a VIP has a score.
    discord_bot.NotificationStore(contest_db.conn).upsert_presence(1, "present", BOT_NOW)

    contest_db.persist_standings_cash_snapshot(1, 5, 100.0, [VipCashStatus("VipA", 10, 90.0)])
    await discord_bot.live(make_settings(), as_context(ctx))
    contest_db.persist_standings_cash_snapshot(1, 15, 80.0, [VipCashStatus("VipA", 10, 90.0)])
    await discord_bot.live(make_settings(), as_context(ctx))

    assert ctx.cards() == [
        [
            (
                "🏀 NBA",
                (
                    f"{_link(1)}\n{STARTED}\n\n💵 Cash line **100.00** · top 10 paid\n\n"
                    "☠️ **VipA** · 90.00 (\u221210.00) · rank 10"
                ),
            )
        ],
        [
            (
                "🏀 NBA",
                (
                    f"{_link(1)}\n{STARTED}\n\n💵 Cash line **80.00** · top 10 paid\n\n"
                    "🤑 **VipA** · 90.00 (+10.00) · rank 10"
                ),
            )
        ],
    ]


@pytest.mark.usefixtures("two_sports")
@pytest.mark.asyncio
async def test_live_no_contests(ctx, as_context, make_settings, contest_db):
    await discord_bot.live(make_settings(), as_context(ctx))

    assert ctx.sent == ["No live contests found."]
    assert ctx.embeds == []


def test_vip_presence_for_contest_present(monkeypatch, tmp_path):
    db_path = tmp_path / "contests.db"
    monkeypatch.setattr(discord_bot, "_db_path", lambda: str(db_path))
    conn = discord_bot.sqlite3.connect(str(db_path))
    discord_bot.NotificationStore(conn).upsert_presence(1, "present", BOT_NOW)
    conn.close()

    assert discord_bot._vip_presence_for_contest(1) == "present"


def test_vip_presence_for_contest_absent(monkeypatch, tmp_path):
    db_path = tmp_path / "contests.db"
    monkeypatch.setattr(discord_bot, "_db_path", lambda: str(db_path))
    conn = discord_bot.sqlite3.connect(str(db_path))
    discord_bot.NotificationStore(conn).upsert_presence(2, "absent", BOT_NOW)
    conn.close()

    assert discord_bot._vip_presence_for_contest(2) == "absent"


def test_vip_presence_for_contest_unknown_suppressed(monkeypatch, tmp_path):
    db_path = tmp_path / "contests.db"
    monkeypatch.setattr(discord_bot, "_db_path", lambda: str(db_path))
    conn = discord_bot.sqlite3.connect(str(db_path))
    discord_bot.NotificationStore(conn).upsert_presence(3, "unknown_capped", BOT_NOW)
    conn.close()

    assert discord_bot._vip_presence_for_contest(3) is None


def test_vip_presence_for_contest_no_cached_row(monkeypatch, tmp_path):
    db_path = tmp_path / "contests.db"
    monkeypatch.setattr(discord_bot, "_db_path", lambda: str(db_path))

    assert discord_bot._vip_presence_for_contest(999) is None
