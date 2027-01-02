"""Tests for the !health, !help, !sports, !upcoming and !sankayadead commands."""

import datetime
import sqlite3
from types import SimpleNamespace

import discord
import pytest
from persistence.builders import insert_contest

from dk_results.bot import discord_bot
from dk_results.discord_announcements import UPCOMING_COLOUR
from dk_results.persistence.notification_store import NotificationStore, VipScan
from tests.bot.conftest import BOT_NOW, stored
from tests.clock_lock import local_tz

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
        (
            "Upcoming contests",
            (
                "**Today, Mon Dec 14**\n"
                f"🏀 **NBA** · 8:15 PM ET · <t:{int(tonight.timestamp())}:R>\n"
                "[NBA [Single Entry]](https://www.draftkings.com/contest/gamecenter/10#/)\n\n"
                "**Below the usual minimum**\n"
                "-# Next one listed for each sport:\n"
                "-# 🏈 NFL · Tue 7:00 AM ET · [Cheap NFL](https://www.draftkings.com/contest/gamecenter/21#/)"
            ),
        )
    ]
    assert ctx.embeds[0].colour == discord.Colour(UPCOMING_COLOUR)


@pytest.mark.asyncio
async def test_upcoming_says_so_when_nothing_is_upcoming(monkeypatch, ctx, as_context, contest_db, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    insert_contest(contest_db, dk_id=1, start_date=stored(BOT_NOW - ONE_HOUR))

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.sent == ["No upcoming contests."]
    assert ctx.embeds == []


def _save_vips(contest_db, dk_id: int, names: tuple[str, ...], *, complete: bool = True) -> None:
    read_at = datetime.datetime.fromisoformat(stored(BOT_NOW - ONE_HOUR))
    NotificationStore(contest_db.conn).save_vip_scan(dk_id, VipScan(names, complete, 1, read_at, read_at))


@pytest.mark.asyncio
@pytest.mark.parametrize(("complete", "prefix"), [(True, ""), (False, "at least: ")], ids=["whole-list", "cut-short"])
async def test_upcoming_shows_the_vip_pick_with_names_and_their_age(
    monkeypatch, ctx, as_context, contest_db, dummy_sport, complete, prefix
):
    with local_tz("UTC"):
        monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
        start = BOT_NOW + ONE_HOUR
        insert_contest(contest_db, dk_id=10, name="Dear", start_date=stored(start))
        insert_contest(contest_db, dk_id=11, name="Cheap", start_date=stored(start), entry_fee=1)
        _save_vips(contest_db, 11, ("Vip_One", "VipTwo"), complete=complete)
        await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [
        ("Upcoming contests", f"{_tonight_card(11, 'Cheap', start)}\n👥 {prefix}Vip\\_One, VipTwo (as of 6:00 AM)")
    ]


def _tonight_card(dk_id: int, name: str, start: datetime.datetime) -> str:
    """The card text for one NBA contest an hour from now, without its VIP line."""
    return (
        "**Today, Mon Dec 14**\n"
        f"🏀 **NBA** · 8:00 AM ET · <t:{int(start.timestamp())}:R>\n"
        f"[{name}](https://www.draftkings.com/contest/gamecenter/{dk_id}#/)"
    )


@pytest.mark.asyncio
async def test_upcoming_has_no_vip_line_when_none_were_found(monkeypatch, ctx, as_context, contest_db, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    start = BOT_NOW + ONE_HOUR
    insert_contest(contest_db, dk_id=10, name="Dear", start_date=stored(start))
    _save_vips(contest_db, 10, ())

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [("Upcoming contests", _tonight_card(10, "Dear", start))]


@pytest.mark.asyncio
async def test_upcoming_drops_only_the_vip_line_when_the_scan_cannot_be_read(
    monkeypatch, ctx, as_context, contest_db, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    start = BOT_NOW + ONE_HOUR
    insert_contest(contest_db, dk_id=10, name="Dear", start_date=stored(start))
    _save_vips(contest_db, 10, ("VipTwo",))

    def locked(self, dk_id):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(NotificationStore, "get_vip_scan", locked)

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [("Upcoming contests", _tonight_card(10, "Dear", start))]


@pytest.mark.asyncio
async def test_upcoming_shows_the_followed_contest_when_the_scans_cannot_be_read(
    monkeypatch, ctx, as_context, contest_db, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    start = BOT_NOW + ONE_HOUR
    insert_contest(contest_db, dk_id=10, name="Dear", start_date=stored(start))
    insert_contest(contest_db, dk_id=11, name="Cheap", start_date=stored(start), entry_fee=1)
    contest_db.follow_upcoming_contest("NBA", 11, now=BOT_NOW)
    NotificationStore(contest_db.conn)
    contest_db.conn.execute("DROP TABLE contest_vip_scans")
    contest_db.conn.execute("CREATE TABLE contest_vip_scans (dk_id INTEGER)")
    contest_db.conn.commit()

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [("Upcoming contests", _tonight_card(11, "Cheap", start))]


def _two_slates(contest_db) -> tuple[datetime.datetime, datetime.datetime]:
    """Two slates today: contest 10 in an hour, and contests 20 and 21 four hours after it."""
    early = BOT_NOW + ONE_HOUR
    late = early + 4 * ONE_HOUR
    insert_contest(contest_db, dk_id=10, name="Early", draft_group=1, start_date=stored(early))
    insert_contest(contest_db, dk_id=20, name="Late", draft_group=2, start_date=stored(late))
    insert_contest(contest_db, dk_id=21, name="Late cheap", draft_group=2, start_date=stored(late), entry_fee=1)
    return early, late


def _two_slate_card(early: datetime.datetime, late: datetime.datetime, late_id: int, late_name: str) -> str:
    return (
        f"{_tonight_card(10, 'Early', early)}\n\n"
        f"🏀 **NBA** · 12:00 PM ET · <t:{int(late.timestamp())}:R>\n"
        f"[{late_name}](https://www.draftkings.com/contest/gamecenter/{late_id}#/)"
    )


@pytest.mark.asyncio
async def test_upcoming_lists_each_slate_of_a_sport_once(monkeypatch, ctx, as_context, contest_db, dummy_sport):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    early, late = _two_slates(contest_db)

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [("Upcoming contests", _two_slate_card(early, late, 20, "Late"))]


@pytest.mark.asyncio
async def test_upcoming_keeps_the_followed_contest_and_other_slates_when_the_scans_cannot_be_read(
    monkeypatch, ctx, as_context, contest_db, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    early, late = _two_slates(contest_db)
    contest_db.follow_upcoming_contest("NBA", 21, now=BOT_NOW)

    def locked(self, dk_id):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(NotificationStore, "get_vip_scan", locked)

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [("Upcoming contests", _two_slate_card(early, late, 21, "Late cheap"))]


def _vip_line(names: str) -> str:
    return f"\n👥 {names} (as of 6:00 AM)"


@pytest.mark.asyncio
@pytest.mark.parametrize("vips", [(), (10,), (20,), (10, 20)], ids=["neither", "first", "second", "both"])
async def test_upcoming_lists_both_slates_whoever_is_in(monkeypatch, ctx, as_context, contest_db, dummy_sport, vips):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    early, late = _two_slates(contest_db)
    insert_contest(contest_db, dk_id=30, name="Tiny", draft_group=3, start_date=stored(late), entry_fee=1)
    for dk_id in vips:
        _save_vips(contest_db, dk_id, ("VipTwo",))

    await discord_bot.upcoming(as_context(ctx))

    first, second = _two_slate_card(early, late, 20, "Late").split("\n\n")
    first += _vip_line("VipTwo") if 10 in vips else ""
    second += _vip_line("VipTwo") if 20 in vips else ""
    assert ctx.cards() == [("Upcoming contests", f"{first}\n\n{second}")]


@pytest.mark.asyncio
async def test_upcoming_lists_the_second_slate_once_the_first_has_locked(
    monkeypatch, ctx, as_context, contest_db, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    insert_contest(contest_db, dk_id=10, name="Early", draft_group=1, start_date=stored(BOT_NOW - ONE_HOUR))
    insert_contest(contest_db, dk_id=20, name="Late", draft_group=2, start_date=stored(BOT_NOW + ONE_HOUR))

    await discord_bot.upcoming(as_context(ctx))

    assert ctx.cards() == [("Upcoming contests", _tonight_card(20, "Late", BOT_NOW + ONE_HOUR))]


@pytest.mark.asyncio
async def test_upcoming_shows_only_the_next_contest_with_nothing_left_today(
    monkeypatch, ctx, as_context, contest_db, dummy_sport
):
    monkeypatch.setattr(discord_bot, "_sport_choices", lambda: {"nba": dummy_sport})
    tomorrow = BOT_NOW + datetime.timedelta(days=1)
    insert_contest(contest_db, dk_id=10, name="Next", draft_group=1, start_date=stored(tomorrow))
    insert_contest(contest_db, dk_id=20, name="Later", draft_group=2, start_date=stored(tomorrow + ONE_HOUR))

    await discord_bot.upcoming(as_context(ctx))

    assert [card[1].count("gamecenter") for card in ctx.cards() if card[1]] == [1]
    assert "[Next]" in str(ctx.cards())
