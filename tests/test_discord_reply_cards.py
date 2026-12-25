"""Builder-level tests for the `!upcoming`, `!live` and `!contests` reply cards: exact text and Discord's limits."""

import dataclasses
import datetime
import re
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from dk_results.discord_announcements import (
    LIVE_COLOUR,
    UPCOMING_COLOUR,
    Card,
    LiveContest,
    UpcomingContest,
    build_live_cards,
    build_upcoming_cards,
)
from dk_results.persistence.contestdatabase import StandingsCashSnapshot, VipCashStatus

EASTERN = ZoneInfo("America/New_York")
TODAY = datetime.date(2026, 12, 25)
START = datetime.datetime(2026, 12, 25, 20, 15, tzinfo=EASTERN)
NO_SCORES = StandingsCashSnapshot((None, None), [])


def _dk(dk_id: int) -> str:
    return f"https://www.draftkings.com/contest/gamecenter/{dk_id}#/"


def test_upcoming_card_matches_the_approved_layout():
    contests = [
        UpcomingContest(
            "CFB", "CFB Single Entry $10 Double Up", 1, datetime.datetime(2026, 12, 26, 12, tzinfo=EASTERN)
        ),
        UpcomingContest("NBA", "NBA $10", 2, datetime.datetime(2026, 12, 25, 12, tzinfo=EASTERN), qualifies=False),
        UpcomingContest(
            "NFL", "NFL GIANT $50 Double Up [Single Entry]", 3, datetime.datetime(2026, 12, 27, 13, tzinfo=EASTERN)
        ),
        UpcomingContest("NFLShowdown", "NFL Showdown (LAR @ SEA)", 4, START),
        UpcomingContest("SOC", "EPL $5", 5, datetime.datetime(2026, 12, 26, 10, tzinfo=EASTERN), qualifies=False),
        UpcomingContest("NHL", "NHL $5", 6, datetime.datetime(2026, 12, 25, 19, tzinfo=EASTERN)),
    ]

    assert build_upcoming_cards(contests, TODAY) == [
        Card(
            "Upcoming contests",
            "**Today, Fri Dec 25**\n"
            f"🏒 **NHL** · 7:00 PM ET · <t:1798243200:R>\n[NHL $5]({_dk(6)})\n\n"
            f"🏈 **NFLShowdown** · 8:15 PM ET · <t:1798247700:R>\n[NFL Showdown (LAR @ SEA)]({_dk(4)})\n\n"
            "**Tomorrow, Sat Dec 26**\n"
            f"🏈 **CFB** · 12:00 PM ET · <t:1798304400:R>\n[CFB Single Entry $10 Double Up]({_dk(1)})\n\n"
            "**Sun Dec 27**\n"
            "🏈 **NFL** · 1:00 PM ET · <t:1798394400:R>\n"
            f"[NFL GIANT $50 Double Up [Single Entry]]({_dk(3)})\n\n"
            "**No qualifying contest yet**\n"
            "-# Next one listed for each sport:\n"
            f"-# 🏀 NBA · Fri 12:00 PM ET · [NBA $10]({_dk(2)})\n"
            f"-# ⚽ SOC · Sat 10:00 AM ET · [EPL $5]({_dk(5)})",
            UPCOMING_COLOUR,
        )
    ]


def test_upcoming_with_only_unqualified_contests_has_no_day_heading():
    [card] = build_upcoming_cards([UpcomingContest("NBA", "NBA $1", 2, START, qualifies=False)], TODAY)
    assert card.text == (
        "**No qualifying contest yet**\n-# Next one listed for each sport:\n"
        f"-# 🏀 NBA · Fri 8:15 PM ET · [NBA $1]({_dk(2)})"
    )


def test_upcoming_splits_a_full_card_without_dropping_a_contest_or_its_day():
    contests = [UpcomingContest("NBA", f"{'n' * 300} {dk_id}", dk_id, START) for dk_id in range(30)]

    cards = build_upcoming_cards(contests, TODAY)

    assert [card.title for card in cards] == ["Upcoming contests"] + ["Upcoming contests (continued)"] * 3
    assert all(card.text.startswith("**Today, Fri Dec 25**\n🏀 **NBA**") for card in cards)
    assert all(len(card.text) <= 4096 for card in cards)
    linked = [int(dk_id) for card in cards for dk_id in re.findall(r"gamecenter/(\d+)#", card.text)]
    assert linked == list(range(30))


def _live(sport_name: str = "NBA", contest_name: str = "Contest", dk_id: int = 1, **facts: Any) -> LiveContest:
    """A live contest with nothing known but its name, then ``facts`` applied."""
    return dataclasses.replace(LiveContest(sport_name, contest_name, dk_id, start=None, snapshot=NO_SCORES), **facts)


def test_live_card_matches_the_approved_layout():
    contests = [
        _live(
            "NBA",
            "NBA Single Entry $25 Double Up",
            1,
            start=datetime.datetime(2026, 12, 25, 10, 25, tzinfo=EASTERN),
            places_paid=420,
            vip_entered=True,
            sheet_link_url="<https://sheet.example/1>",
        ),
        _live(
            "NFLShowdown",
            "NFL Showdown Single Entry $25 Double Up (KC @ DEN)",
            2,
            start=datetime.datetime(2026, 12, 25, 9, 35, tzinfo=EASTERN),
            snapshot=StandingsCashSnapshot(
                (1420, 84.5), [VipCashStatus("VIP one", 88, 97.25), VipCashStatus("VIP_two", 1903, 71.0)]
            ),
            places_paid=1420,
            vip_entered=True,
            sheet_link_url="<https://sheet.example/2>",
        ),
        _live(
            "NHL",
            "NHL Single Entry $25 Double Up",
            3,
            start=datetime.datetime(2026, 12, 25, 10, tzinfo=EASTERN),
            places_paid=100,
            vip_entered=False,
        ),
    ]

    assert build_live_cards(contests, "https://dashboard.example") == [
        Card(
            "Live contests",
            "🏀 **NBA** · 10:25 AM ET · <t:1798212300:R>\n"
            f"[NBA Single Entry $25 Double Up]({_dk(1)})\n"
            "💵 Top 420 paid · ⭐ VIP entered, no scores yet\n"
            "📈 [Dashboard](https://dashboard.example/live/nba) | 📊 [Sheet](https://sheet.example/1)\n\n"
            "🏈 **NFLShowdown** · 9:35 AM ET · <t:1798209300:R>\n"
            f"[NFL Showdown Single Entry $25 Double Up (KC @ DEN)]({_dk(2)})\n"
            "💵 Cash line **84.50** · top 1,420 paid\n"
            "🤑 **VIP one** · 97.25 (+12.75) · rank 88\n"
            "☠️ **VIP\\_two** · 71.00 (\u221213.50) · rank 1,903\n"
            "📈 [Dashboard](https://dashboard.example/live/nflshowdown) | 📊 [Sheet](https://sheet.example/2)\n\n"
            "🏒 **NHL** · 10:00 AM ET · <t:1798210800:R>\n"
            f"[NHL Single Entry $25 Double Up]({_dk(3)})\n"
            "💵 Top 100 paid · ⭐ No VIP entered\n"
            "📈 [Dashboard](https://dashboard.example/live/nhl)",
            LIVE_COLOUR,
        )
    ]


def test_live_card_leaves_out_every_unknown_fact():
    [card] = build_live_cards([_live()])
    assert card.text == f"🏀 **NBA**\n[Contest]({_dk(1)})"


@pytest.mark.parametrize(
    ("facts", "expected"),
    [
        ({"places_paid": 420}, "💵 Top 420 paid"),
        ({"snapshot": StandingsCashSnapshot((5, 84.5), [])}, "💵 Cash line **84.50**"),
        (
            {"snapshot": StandingsCashSnapshot((5, 84.5), []), "places_paid": 9, "vip_entered": False},
            "💵 Cash line **84.50** · top 9 paid · ⭐ No VIP entered",
        ),
        ({"vip_entered": True}, "⭐ VIP entered, no scores yet"),
        ({"snapshot": StandingsCashSnapshot((5, 0.0), []), "vip_entered": False}, "⭐ No VIP entered"),
        (
            {"snapshot": StandingsCashSnapshot((5, 0.0), [VipCashStatus("a", 1, 0.0)])},
            "⭐ **a** entered, no scores yet",
        ),
        ({"snapshot": StandingsCashSnapshot((5, None), [VipCashStatus("a", 3, 9.0)])}, "🤑 **a** · 9.00 · rank 3"),
        ({"snapshot": StandingsCashSnapshot((5, None), [VipCashStatus("a", None, None)])}, "☠️ **a**"),
    ],
)
def test_live_card_with_partial_facts(facts, expected):
    [card] = build_live_cards([_live(**facts)])
    assert card.text == f"🏀 **NBA**\n[Contest]({_dk(1)})\n{expected}"


ZERO_LINE = "💵 Cash line **0.00** · top 100 paid"


@pytest.mark.parametrize(
    ("cash_points", "vips", "expected"),
    [
        (0.0, [("VIP one", 51, 0.0)], "💵 Top 100 paid\n⭐ **VIP one** entered, no scores yet"),
        (
            0,
            [("VIP one", 51, 0.0), ("VIP_two", 51, None), ("VIP three", None, 0)],
            "💵 Top 100 paid\n⭐ **VIP one**, **VIP\\_two**, **VIP three** entered, no scores yet",
        ),
        (
            0.0,
            [("a", 1, 2.5), ("b", 101, 0.0)],
            f"{ZERO_LINE}\n🤑 **a** · 2.50 (+2.50) · rank 1\n☠️ **b** · 0.00 (+0.00) · rank 101",
        ),
        (0.0, [("a", 101, -1.0)], f"{ZERO_LINE}\n☠️ **a** · -1.00 (\u22121.00) · rank 101"),
        (
            4.5,
            [("a", 101, 0.0)],
            "💵 Cash line **4.50** · top 100 paid\n☠️ **a** · 0.00 (\u22124.50) · rank 101",
        ),
        (
            -1.0,
            [("a", 51, 0.0)],
            "💵 Cash line **-1.00** · top 100 paid\n🤑 **a** · 0.00 (+1.00) · rank 51",
        ),
        (0.0, [], "💵 Top 100 paid · ⭐ VIP entered, no scores yet"),
    ],
)
def test_live_card_shows_scores_only_once_points_come_in(cash_points, vips, expected):
    snapshot = StandingsCashSnapshot((100, cash_points), [VipCashStatus(*vip) for vip in vips])
    [card] = build_live_cards([_live(snapshot=snapshot, places_paid=100, vip_entered=True)])
    assert card.text == f"🏀 **NBA**\n[Contest]({_dk(1)})\n{expected}"


def _with_vips(dk_id: int, count: int) -> LiveContest:
    vips = [VipCashStatus(f"c{dk_id}vip{number:03d}", number, 50.0) for number in range(count)]
    return _live(dk_id=dk_id, snapshot=StandingsCashSnapshot((5, 40.0), vips))


def test_live_splits_a_full_card_between_contests():
    contests = [_with_vips(dk_id, 40) for dk_id in range(5)]

    cards = build_live_cards(contests)

    assert [card.title for card in cards] == ["Live contests"] + ["Live contests (continued)"] * 2
    # Each contest alone gives its whole block, so no block was broken.
    whole = [build_live_cards([contest])[0].text for contest in contests]
    assert [card.text for card in cards] == [f"{whole[0]}\n\n{whole[1]}", f"{whole[2]}\n\n{whole[3]}", whole[4]]


def test_live_splits_inside_a_contest_only_when_it_alone_is_too_long():
    cards = build_live_cards([_with_vips(1, 200), _with_vips(2, 1)])

    assert len(cards) > 1
    assert all(len(card.text) <= 4096 for card in cards)
    assert all(card.text.startswith("🏀 **NBA**\n") for card in cards)
    shown = [name for card in cards for name in re.findall(r"c\dvip\d{3}", card.text)]
    assert shown == [f"c1vip{number:03d}" for number in range(200)] + ["c2vip000"]


@pytest.mark.parametrize(
    ("name", "link_text"),
    [
        ("NFL $50 Double Up [Single Entry]", "NFL $50 Double Up [Single Entry]"),
        ("[A] and [B]", "[A] and [B]"),
        ("(LAR @ SEA)", "(LAR @ SEA)"),
        ("a_b *c* ~d~", "a_b *c* ~d~"),
        ("Open [Single Entry", "Open (Single Entry"),
        ("Close] Entry", "Close) Entry"),
        ("Back ]to[ front", "Back )to( front"),
        ("Nested [a [b]]", "Nested (a (b))"),
        ("[x](y)", "(x)(y)"),
        ("@everyone", "@\u200beveryone"),
    ],
)
def test_contest_name_as_link_text(name, link_text):
    [live] = build_live_cards([_live(contest_name=name)])
    assert live.text == f"🏀 **NBA**\n[{link_text}]({_dk(1)})"
    [upcoming] = build_upcoming_cards([UpcomingContest("NBA", name, 1, START, qualifies=False)], TODAY)
    assert upcoming.text.endswith(f" · [{link_text}]({_dk(1)})")
