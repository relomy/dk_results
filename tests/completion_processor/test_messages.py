"""The exact Discord text and stored record of each CompletionProcessor milestone.

Every announcement is asserted verbatim (sport emoji, names, dates, DK id, links),
alongside the notification kind it records and the presence query it makes.
"""

import datetime

import pytest

from dk_results.completion_processor.messages import _parse_start_date, relative_time
from dk_results.notifications.vip_presence import VIP_PRESENT
from tests.clock_lock import local_tz

LINKED = {
    "sport_emoji": {"NBA": "🔥"},
    "spreadsheet_id": "sheet1",
    "sheet_gid_map": {"NBA": 7},
    "dashboard_base_url": "https://dash.example/",
    "vips": ["FooBar"],
}
DK_LINK = "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/42#/>)"
LINK_LINE = (
    f"{DK_LINK} | 📈 [Dashboard](<https://dash.example/live/nba?contest=42>)"
    " | 📊 [Sheet](<https://docs.google.com/spreadsheets/d/sheet1/edit#gid=7>)"
)


def test_warning_announcement_text_kind_and_presence_query(run_warning, make_presence, scenario, stored_events):
    presence = make_presence(VIP_PRESENT)
    sender = run_warning(presence=presence, **LINKED)
    assert sender.messages == [
        f"Contest starting soon (25m): 🔥 NBA — Main Slate\n• 🕒 Mon 8:00 PM ET (⏳ 25m)\n{LINK_LINE}"
    ]
    assert stored_events(scenario.dk_id) == ["warning:25"]
    assert presence.calls == [(scenario.dk_id, scenario.far_start, ["FooBar"])]


def test_live_announcement_text_kind_and_presence_query(run_live, make_presence, scenario, stored_events):
    presence = make_presence(VIP_PRESENT)
    sender = run_live(presence=presence, **LINKED)
    assert sender.messages == [f"Contest started: 🔥 NBA — Main Slate\n{LINK_LINE}"]
    assert stored_events(scenario.dk_id) == ["live"]
    assert presence.calls[0] == (scenario.dk_id, scenario.started, ["FooBar"])


def test_completed_announcement_text_kind_and_presence_query(run_completed, make_presence, scenario, stored_events):
    presence = make_presence("unknown")
    sender = run_completed(presence=presence, **LINKED)
    assert sender.messages == [f"🏁 Contest ended: 🔥 NBA — Main Slate\n{LINK_LINE}"]
    assert stored_events(scenario.dk_id) == ["live", "completed"]
    assert presence.calls == [(scenario.dk_id, scenario.started, ["FooBar"])]


def test_announcement_without_sheet_or_dashboard_links_only_draftkings(run_live, scenario, bare_text):
    sender = run_live()
    assert sender.messages == [bare_text("Contest started", name=scenario.name, dk_id=scenario.dk_id)]


@pytest.mark.parametrize(
    ("start", "now", "shown"),
    [
        ("2024-01-01 12:00:00", datetime.datetime(2024, 1, 1, 10, 30), "1h30m"),
        ("2024-01-01 12:00:00", datetime.datetime(2024, 1, 1, 11, 59, 59), "1s"),
        ("2024-01-01 12:00:00", datetime.datetime(2024, 1, 1, 12, 0, 0), None),
        ("2024-01-01 12:00:00", datetime.datetime(2024, 1, 1, 12, 0, 1), None),
        (
            "2024-01-01T12:00:00+00:00",
            datetime.datetime(2024, 1, 1, 10, 30, tzinfo=datetime.UTC),
            "1h30m",
        ),
    ],
    ids=["hours-and-minutes", "one-second-left", "starts-now", "already-started", "timezone-aware"],
)
def test_time_left_is_shown_only_while_the_start_is_ahead(start, now, shown):
    # Not through `run_live`: the contest DB compares the same `now`, so a start still ahead is not live.
    assert relative_time(start, now) == shown


def test_live_announcement_with_an_unparseable_start_date_is_still_sent(run_live, make_presence, scenario, bare_text):
    # Sorts before any real timestamp, so the DB still treats the contest as started.
    sender = run_live(start="1999-xx", presence=make_presence(VIP_PRESENT))
    assert sender.messages == [bare_text("Contest started", name=scenario.name, dk_id=scenario.dk_id)]


def test_warning_shows_whole_minutes_left_and_links_the_sheet_and_dashboard(run_warning, scenario):
    start = datetime.datetime.fromisoformat(scenario.far_start)
    sender = run_warning(
        at=start - datetime.timedelta(minutes=13, seconds=30),
        spreadsheet_id="test-sheet",
        sheet_gid_map={"NBA": 123},
        dashboard_base_url="https://dashboard.example",
    )
    assert sender.messages == [
        "\n".join(
            [
                "Contest starting soon (25m): 🏀 NBA — Main Slate",
                "• 🕒 Mon 8:00 PM ET (⏳ 13m)",
                (
                    f"{DK_LINK} | 📈 [Dashboard](<https://dashboard.example/live/nba?contest=42>)"
                    " | 📊 [Sheet](<https://docs.google.com/spreadsheets/d/test-sheet/edit#gid=123>)"
                ),
            ]
        )
    ]


def test_announcement_for_a_sport_without_an_emoji_uses_the_default_marker(run_live, scenario, bare_text):
    sender = run_live(sport_emoji={})
    expected = bare_text("Contest started", name=scenario.name, dk_id=scenario.dk_id)
    assert sender.messages == [expected.replace("🏀", "🏟️")]


def test_start_date_is_read_from_a_datetime_or_an_iso_string_and_absent_for_anything_else():
    start = datetime.datetime(2026, 1, 1, 12, 0, 0)
    assert _parse_start_date(start) == start
    assert _parse_start_date("2026-01-01 12:00:00") == start
    assert _parse_start_date("bad-date") is None
    assert _parse_start_date(None) is None


def test_time_left_is_read_from_a_datetime_or_an_iso_string_and_absent_for_anything_else():
    now = datetime.datetime(2026, 1, 1, 12, 0, 0) - datetime.timedelta(minutes=90)
    assert relative_time("2026-01-01 12:00:00", now) == "1h30m"
    assert relative_time("bad-date", now) is None
    assert relative_time("", now) is None


def test_milestone_with_a_dashboard_and_no_sheet_leaves_the_sheet_out(run_live):
    sender = run_live(dashboard_base_url="https://dashboard.example")
    assert sender.messages == [
        f"Contest started: 🏀 NBA — Main Slate\n{DK_LINK} | 📈 [Dashboard](<https://dashboard.example/live/nba?contest=42>)"
    ]


@pytest.mark.parametrize(
    ("zone", "start", "shown"),
    [
        ("America/New_York", "2026-12-17 20:15:00", "Thu 8:15 PM ET"),
        ("America/New_York", "2026-07-04 00:05:00", "Sat 12:05 AM ET"),
        ("UTC", "2026-12-18 01:15:00", "Thu 8:15 PM ET"),
    ],
    ids=["pi", "midnight", "other-machine"],
)
def test_warning_start_time_is_eastern_whatever_the_machines_zone(run_warning, zone, start, shown):
    with local_tz(zone):
        moment = datetime.datetime.fromisoformat(start).astimezone(datetime.UTC) - datetime.timedelta(minutes=20)
        sender = run_warning(start=start, at=moment)
    assert sender.messages[0].splitlines()[1] == f"• 🕒 {shown} (⏳ 20m)"
