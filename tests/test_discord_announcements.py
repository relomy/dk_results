"""Builder-level tests for the shared Discord announcement chrome.

Asserts exact output text per kind — the single place formatted layout is
verified, so call-site tests don't have to re-assert full formatting.
"""

import datetime
from decimal import Decimal

import pytest

from dk_results.discord_announcements import (
    DISCORD_ROLE_MAP,
    CashedVip,
    MissedVip,
    SoftFinishSummary,
    build_bonus_achievement_announcement,
    build_double_up_found_announcement,
    build_milestone_announcement,
    build_soft_finish_announcement,
    dashboard_link,
    dk_and_links_parts,
    escape_name,
    relative_time_from_seconds,
    sheet_link,
    sport_emoji,
)
from dk_results.domain.contest import Contest


def _contest_payload(dk_id: int, *, entry_fee=10, entries=200):
    return {
        "sd": "1700000000000",
        "n": "Test Contest",
        "id": dk_id,
        "dg": 10,
        "po": 0,
        "m": entries,
        "a": entry_fee,
        "ec": 0,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }


def test_sport_emoji_default_and_override():
    assert sport_emoji("UNKNOWN") == "🏟️"
    assert sport_emoji("NBA") == "🏀"
    assert sport_emoji("NBA", {"NBA": "🎯"}) == "🎯"
    assert sport_emoji("OTHER", {"NBA": "🎯"}) == "🏟️"


def test_relative_time_from_seconds_formats_compact_duration():
    assert relative_time_from_seconds(5) == "5s"
    assert relative_time_from_seconds(13 * 60) == "13m"
    assert relative_time_from_seconds(90061) == "1d1h1m"


def test_dk_and_links_parts_with_sheet_link():
    dk_part, links_part = dk_and_links_parts(1, "NBA", "<https://sheet.example/1>", "https://dashboard.example")
    assert dk_part == "🔗 DK: [1](<https://www.draftkings.com/contest/gamecenter/1#/>)"
    assert links_part == (
        "📈 Dashboard: [NBA](<https://dashboard.example/live/nba>) | 📊 Sheet: [NBA](<https://sheet.example/1>)"
    )


def test_dashboard_link_uses_configured_origin_and_direct_variant_route():
    assert dashboard_link("NFLShowdown", "https://dashboard.example/") == (
        "<https://dashboard.example/live/nflshowdown>"
    )
    assert dashboard_link("PGAShowdown", "https://dashboard.example") == "<https://dashboard.example/live/pgashowdown>"
    assert dashboard_link("NBA", "") is None


def test_dk_and_links_parts_no_sheet_link():
    dk_part, links_part = dk_and_links_parts(1, "NBA", None)
    assert dk_part == "🔗 DK: [1](<https://www.draftkings.com/contest/gamecenter/1#/>)"
    assert links_part == "📊 Sheet: n/a"


def test_dk_and_links_parts_dashboard_without_sheet_link():
    _, links_part = dk_and_links_parts(1, "NBAShowdown", None, "https://dashboard.example")
    assert links_part == "📈 Dashboard: [NBAShowdown](<https://dashboard.example/live/nbashowdown>)"


def test_dk_and_links_parts_sheet_without_dashboard():
    _, links_part = dk_and_links_parts(1, "NBA", "<https://sheet.example/1>", None)
    assert links_part == "📊 Sheet: [NBA](<https://sheet.example/1>)"


def test_sheet_link_requires_spreadsheet_id_and_gid():
    assert sheet_link(None, {"NBA": 1}, "NBA") is None
    assert sheet_link("sheet-id", {}, "NBA") is None
    assert sheet_link("sheet-id", {"NBA": 123}, "NBA") == (
        "<https://docs.google.com/spreadsheets/d/sheet-id/edit#gid=123>"
    )


def test_build_milestone_announcement_before_the_start():
    msg = build_milestone_announcement(
        prefix="Contest starting soon (25m)",
        sport_name="NBA",
        contest_name="Test Contest",
        dk_id=123,
        upcoming_start=datetime.datetime(2026, 12, 17, 20, 15),
        relative_time="13m",
        sheet_link_url="<https://sheet.example/1>",
        dashboard_base_url="https://dashboard.example",
    )
    assert msg == (
        "Contest starting soon (25m): 🏀 NBA — Test Contest\n"
        "• 🕒 Thu 8:15 PM ET (⏳ 13m)\n"
        "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/123#/>)"
        " | 📈 [Dashboard](<https://dashboard.example/live/nba>) | 📊 [Sheet](<https://sheet.example/1>)"
    )


def test_build_milestone_announcement_after_the_start_has_no_time_and_only_configured_links():
    msg = build_milestone_announcement(
        prefix="Contest ended", sport_name="UNKNOWN", contest_name="Test Contest", dk_id=1
    )
    assert msg == (
        "Contest ended: 🏟️ UNKNOWN — Test Contest\n• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/1#/>)"
    )


def test_build_double_up_found_announcement_skips_nba_showdown():
    # NBAShowdown contests are inserted by hand; it stays out of the role map
    # so it never posts double-up-found announcements.
    contest = Contest.from_lobby(_contest_payload(1, entry_fee=25, entries=91), "NBAShowdown")
    assert build_double_up_found_announcement("NBAShowdown", [contest]) is None


def test_escape_name_shows_markdown_literally_and_breaks_mentions():
    assert escape_name("a_x *b* ~c~ `d` |e| [f](g) \\h") == r"a\_x \*b\* \~c\~ \`d\` \|e\| \[f\](g) \\h"
    assert escape_name("@everyone @here <@&123> <@456> <@!789>") == (
        "@\u200beveryone @\u200bhere \\<@\u200b&123\\> \\<@\u200b456\\> \\<@\u200b!789\\>"
    )
    assert escape_name("NFL Showdown $25 Double Up (HOU @ PHI)") == "NFL Showdown $25 Double Up (HOU @ PHI)"


def _soft_finish(summary, **kwargs):
    return build_soft_finish_announcement(
        summary, sport_name="NFLShowdown", contest_name="Double_Up (HOU @ PHI)", dk_id=1, **kwargs
    ).splitlines()


def test_build_soft_finish_announcement_full_layout():
    summary = SoftFinishSummary(
        top_score="76.21",
        cashing_score="56.01",
        cashed=(
            CashedVip("Aj_cray", 12, Decimal("71.40"), Decimal("15.39"), 5000),
            CashedVip("cglenn91", 1048, Decimal("56.01"), Decimal("0.00"), 123456, more_cashed=2, total_cents=130000),
        ),
        vips_entered=5,
        missed=(MissedVip("a*b", Decimal("-2.30")), MissedVip("late", None)),
        places_paid=1300,
        entries=2681,
    )
    assert _soft_finish(
        summary, sheet_link_url="<https://sheet.example/1>", dashboard_base_url="https://dashboard.example"
    ) == [
        r"🏁 Contest soft-finished: 🏈 NFLShowdown — Double\_Up (HOU @ PHI)",
        "• 🏆 Top 76.21 | 💵 Cash line 56.01 | 1,300 of 2,681 paid",
        "• ⭐ VIPs cashed (2 of 5)",
        r"   12\. Aj\_cray: 71.40 (+15.39), $50",
        r"   1048\. cglenn91: 56.01 (+0.00), $1,234.56 (+2 more cashed, $1,300 total)",
        r"• ❌ Missed: a\*b (-2.30), late",
        (
            "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/1#/>)"
            " | 📈 [Dashboard](<https://dashboard.example/live/nflshowdown>) | 📊 [Sheet](<https://sheet.example/1>)"
        ),
    ]


@pytest.mark.parametrize(
    ("facts", "scores", "vips"),
    [
        ({}, "", "• ⭐ VIPs cashed: none"),
        ({"vips_entered": 0, "places_paid": 10}, " | 10 paid", "• ⭐ VIPs cashed: none"),
        ({"vips_entered": 3, "entries": 90}, "", "• ⭐ VIPs cashed (0 of 3)"),
        ({"cashed_may_be_incomplete": True}, "", "• ⭐ VIPs cashed (visible rows): none"),
    ],
    ids=["nothing-known", "no-vip-entered", "all-missed", "partial-board"],
)
def test_build_soft_finish_announcement_leaves_out_what_is_not_known(facts, scores, vips):
    lines = _soft_finish(SoftFinishSummary(top_score="9.00", cashing_score="5.00", **facts), is_update=True)
    assert lines == [
        r"🏁 Contest soft-finished (updated): 🏈 NFLShowdown — Double\_Up (HOU @ PHI)",
        f"• 🏆 Top 9.00 | 💵 Cash line 5.00{scores}",
        vips,
        "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/1#/>)",
    ]


def test_build_bonus_achievement_announcement_has_no_sheet_link_or_entry_fee():
    msg = build_bonus_achievement_announcement("GOLF", "Rory McIlroy (34.7%) recorded an eagle (+8 pts) (VIPs: zeta)")
    assert msg == "⛳ GOLF — Rory McIlroy (34.7%) recorded an eagle (+8 pts) (VIPs: zeta)"
    assert "Sheet" not in msg
    assert "Entry" not in msg


def test_build_double_up_found_announcement_mapped_sport():
    contest = Contest.from_lobby(_contest_payload(1, entry_fee=5, entries=125), "NBA")
    msg = build_double_up_found_announcement("NBA", [contest])
    # The date bullet is derived from the same fixture, matching Contest.start_dt's
    # own (independently tested) conversion, so this stays an exact-output
    # assertion of the announcement assembly without hardcoding a timezone-
    # dependent literal.
    expected_date = f"{contest.start_dt:%Y-%m-%d}"
    assert msg == (
        ":basketball: New double-up found: 🏀 NBA — Test Contest\n"
        f"• 🕒 {expected_date}\n"
        "• 💰 Entry: 5 | Entries: 125\n"
        "• 🔗 DK: [1](<https://www.draftkings.com/contest/gamecenter/1#/>) "
        "<@&1034206287153594470>"
    )


def test_build_double_up_found_announcement_neutralizes_the_contest_name_and_keeps_the_role_ping():
    contest = Contest.from_lobby(_contest_payload(1) | {"n": "*Big* @everyone <@&99>"}, "NBA")
    msg = build_double_up_found_announcement("NBA", [contest])
    assert msg is not None
    assert msg.splitlines()[0] == (
        ":basketball: New double-up found: 🏀 NBA — \\*Big\\* @\u200beveryone \\<@\u200b&99\\>"
    )
    assert msg.endswith(" <@&1034206287153594470>")


def test_build_double_up_found_announcement_joins_multiple_contests():
    contests = [
        Contest.from_lobby(_contest_payload(1), "NBA"),
        Contest.from_lobby(_contest_payload(2), "NBA"),
    ]
    msg = build_double_up_found_announcement("NBA", contests)
    assert msg is not None
    assert msg.count("New double-up found") == 2
    assert "\n\n" in msg


def test_build_double_up_found_announcement_gates_unmapped_sport():
    contest = Contest.from_lobby(_contest_payload(1), "MLB")
    assert build_double_up_found_announcement("MLB", [contest]) is None


def test_build_double_up_found_announcement_no_contests():
    assert build_double_up_found_announcement("NBA", []) is None


def test_discord_role_map_unchanged():
    assert DISCORD_ROLE_MAP == {
        "NBA": (":basketball:", "<@&1034206287153594470>"),
        "CFB": (":football:", "<@&1034214536544268439>"),
        "GOLF": (":golf:", "<@&1040014001452630046>"),
        "NFLShowdown": ("<:stonks:858081117876518964>", "<@&1312478274085191770>"),
    }
