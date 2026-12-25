"""Builder-level tests for the `!upcoming`, `!live` and `!contests` reply cards: exact text and Discord's limits."""

import datetime
import re
from zoneinfo import ZoneInfo

import pytest

from dk_results.discord_announcements import (
    LIVE_COLOUR,
    UPCOMING_COLOUR,
    Card,
    UpcomingContest,
    build_live_cards,
    build_upcoming_cards,
    card_messages,
)
from dk_results.persistence.contestdatabase import StandingsCashSnapshot, VipCashStatus

EASTERN = ZoneInfo("America/New_York")
TODAY = datetime.date(2026, 12, 25)
START = datetime.datetime(2026, 12, 25, 20, 15, tzinfo=EASTERN)
NO_SCORES = StandingsCashSnapshot((None, None), [])

# The masked-link rule of simple-markdown, the parser Discord's client markdown began from.
MASKED_LINK = re.compile(r"\[((?:\[[^\]]*\]|[^\[\]]|\](?=[^\[]*\]))*)\]\(([^\s)]*)\)")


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
            f"[NFL GIANT $50 Double Up \\[Single Entry\\]]({_dk(3)})\n\n"
            "**No qualifying contest yet**\n"
            "-# Next one listed for each sport:\n"
            f"-# 🏀 NBA · Fri 12:00 PM ET · [NBA $10]({_dk(2)})\n\n"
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


def test_live_card_matches_the_approved_layout():
    cards = build_live_cards(
        sport_name="NFLShowdown",
        contest_name="NFL Showdown (LAR @ SEA)",
        dk_id=1,
        start=START,
        snapshot=StandingsCashSnapshot(
            (420, 84.5), [VipCashStatus("VIP one", 88, 97.25), VipCashStatus("VIP_two", 1903, 71.0)]
        ),
        places_paid=1420,
        vip_entered=True,
        sheet_link_url="<https://sheet.example/1>",
        dashboard_base_url="https://dashboard.example",
    )
    assert cards == [
        Card(
            "🏈 NFLShowdown",
            f"[NFL Showdown (LAR @ SEA)]({_dk(1)})\n"
            "-# Started 8:15 PM ET · <t:1798247700:R>\n\n"
            "💵 Cash line **84.50** · top 1,420 paid\n\n"
            "🤑 **VIP one** · 97.25 (+12.75) · rank 88\n"
            "☠️ **VIP\\_two** · 71.00 (\u221213.50) · rank 1,903\n\n"
            "📈 [Dashboard](https://dashboard.example/live/nflshowdown) | 📊 [Sheet](https://sheet.example/1)",
            LIVE_COLOUR,
        )
    ]


def test_live_card_leaves_out_every_unknown_fact():
    [card] = build_live_cards(sport_name="NBA", contest_name="Contest", dk_id=1, start=None, snapshot=NO_SCORES)
    assert card.text == f"[Contest]({_dk(1)})"


@pytest.mark.parametrize(
    ("snapshot", "places_paid", "expected"),
    [
        (NO_SCORES, 420, "💵 Top 420 paid"),
        (StandingsCashSnapshot((5, 84.5), []), None, "💵 Cash line **84.50**"),
        (StandingsCashSnapshot((5, None), [VipCashStatus("a", 3, 9.0)]), None, "🤑 **a** · 9.00 · rank 3"),
        (StandingsCashSnapshot((5, None), [VipCashStatus("a", None, None)]), None, "☠️ **a**"),
    ],
)
def test_live_card_with_partial_scores(snapshot, places_paid, expected):
    [card] = build_live_cards(
        sport_name="NBA", contest_name="Contest", dk_id=1, start=None, snapshot=snapshot, places_paid=places_paid
    )
    assert card.text == f"[Contest]({_dk(1)})\n\n{expected}"


def test_live_splits_a_full_card_without_dropping_a_vip():
    vips = [VipCashStatus(f"vip{number:03d}", number, 50.0) for number in range(200)]
    cards = build_live_cards(
        sport_name="NBA", contest_name="Contest", dk_id=1, start=START, snapshot=StandingsCashSnapshot((5, 40.0), vips)
    )
    assert [card.title for card in cards] == ["🏀 NBA"] + ["🏀 NBA (continued)"] * (len(cards) - 1)
    assert len(cards) > 1
    assert all(len(card.text) <= 4096 for card in cards)
    shown = [name for card in cards for name in re.findall(r"vip\d{3}", card.text)]
    assert shown == [vip.vip_name for vip in vips]


@pytest.mark.parametrize("name", ["NFL GIANT $50 Double Up [Single Entry]", "a ] b", "(LAR @ SEA)", "[x](y) *z*"])
def test_a_contest_name_stays_one_link_to_its_contest(name):
    [card] = build_live_cards(sport_name="NFL", contest_name=name, dk_id=7, start=None, snapshot=NO_SCORES)
    match = MASKED_LINK.fullmatch(card.text)
    assert match is not None
    assert re.sub(r"\\(.)", r"\1", match[1]) == name
    assert match[2] == _dk(7)


def test_a_contest_name_cannot_mention():
    [card] = build_live_cards(sport_name="NFL", contest_name="@everyone", dk_id=7, start=None, snapshot=NO_SCORES)
    assert card.text == f"[@\u200beveryone]({_dk(7)})"


def test_card_messages_holds_ten_cards_per_message_in_order():
    cards = [Card(str(number), "text", 0) for number in range(23)]
    messages = card_messages(cards)
    assert [len(message) for message in messages] == [10, 10, 3]
    assert [card for message in messages for card in message] == cards


def test_card_messages_stays_within_the_text_limit():
    cards = [Card("title", "x" * 2500, 0) for _ in range(5)]
    assert [len(message) for message in card_messages(cards)] == [2, 2, 1]


def test_card_messages_of_nothing_is_nothing():
    assert card_messages([]) == []
