"""CompletionProcessor starting-soon warnings: the VIPs named and the contest picked for them."""

import datetime
import logging

from dk_results.notifications.vip_presence import VIP_UNKNOWN, VIP_UNKNOWN_CAPPED
from dk_results.persistence.notification_store import NotificationStore

START = "2099-06-01 20:00:00"


def _at(**delta) -> datetime.datetime:
    return datetime.datetime(2099, 6, 1, 20, 0) - datetime.timedelta(**delta)


def test_the_warning_names_every_vip(conn, sender, insert_contest, make_processor, make_entrants):
    insert_contest(start_date=START)
    processor = make_processor(
        results=make_entrants({1: [("vip_one",), ("viptwo",)]}),
        sender=sender,
        vips=["Vip_One", "VipTwo"],
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert sender.messages[0].splitlines()[2] == "• 👥 VIPs in: Vip\\_One, VipTwo"


def test_a_cut_short_read_says_at_least(conn, sender, insert_contest, make_processor, make_entrants):
    insert_contest(start_date=START)
    processor = make_processor(
        results=make_entrants({1: [("viptwo",), RuntimeError("boom")]}),
        sender=sender,
        vips=["VipTwo"],
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert "• 👥 VIPs in at least: VipTwo" in sender.messages[0].splitlines()


def test_names_nobody_has_reread_for_hours_say_at_least(conn, sender, insert_contest, make_processor, make_entrants):
    insert_contest(start_date=START)
    entrants = make_entrants({1: [("viptwo",)]})

    def run(minutes):
        make_processor(
            results=entrants, sender=sender, vips=["VipTwo"], warning_schedule=[25], now=_at(minutes=minutes)
        ).run(conn)

    run(180)
    entrants.contests[1] = [RuntimeError("boom")]
    run(20)
    assert "• 👥 VIPs in at least: VipTwo" in sender.messages[0].splitlines()


def test_a_failed_read_sends_what_the_gate_allows_without_names(
    conn, sender, insert_contest, make_processor, make_presence, make_entrants
):
    insert_contest(start_date=START)
    processor = make_processor(
        results=make_entrants({1: [RuntimeError("boom")]}),
        sender=sender,
        presence=make_presence(VIP_UNKNOWN_CAPPED),
        vips=["VipTwo"],
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert len(sender.messages) == 1
    assert "VIPs" not in sender.messages[0]


def test_the_gate_still_suppresses(
    conn, sender, insert_contest, make_processor, make_presence, stored_events, make_entrants
):
    insert_contest(start_date=START)
    processor = make_processor(
        results=make_entrants({}),
        sender=sender,
        presence=make_presence(VIP_UNKNOWN),
        vips=["VipTwo"],
        warning_schedule=[60, 25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert sender.messages == []
    assert stored_events() == []


def test_a_late_vip_in_an_earlier_contest_gets_one_message_and_nothing_is_resent(
    conn, sender, insert_contest, make_processor, make_entrants
):
    insert_contest(dk_id=1, name="Dear", start_date=START, entry_fee=25)
    insert_contest(dk_id=2, name="Cheap", start_date=START, entry_fee=2)
    entrants = make_entrants({1: [("x",)], 2: [("viptwo",)]})

    def run(minutes):
        make_processor(
            results=entrants, sender=sender, vips=["VipTwo"], warning_schedule=[60, 30, 15], now=_at(minutes=minutes)
        ).run(conn)

    run(29)
    entrants.contests[1] = [("viptwo",)]
    run(14)
    run(9)
    assert [message.splitlines()[0] for message in sender.messages] == [
        "Contest starting soon (30m): 🏀 NBA — Cheap",
        "Contest starting soon (15m): 🏀 NBA — Dear",
    ]


def test_a_sport_whose_saved_scan_cannot_be_read_is_skipped_not_guessed(
    conn, sender, insert_contest, make_processor, make_sport, stored_events, caplog
):
    insert_contest(dk_id=1, name="Unread", start_date=START)
    insert_contest(dk_id=2, name="Other", start_date=START, sport="NFL")
    processor = make_processor(
        results=None,
        sender=sender,
        sport_choices={"NBA": make_sport("NBA"), "NFL": make_sport("NFL")},
        sport_emoji={"NFL": "🏈"},
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    NotificationStore(conn)
    conn.execute("INSERT INTO contest_vip_scans VALUES (1, 'garbled', 1, 1, NULL, '2099-06-01 19:00:00')")

    processor.run(conn)

    assert [message.splitlines()[0] for message in sender.messages] == ["Contest starting soon (25m): 🏈 NFL — Other"]
    assert stored_events(1) == []
    assert ("dk_results.completion_processor", logging.ERROR, "warning failed for NBA") in caplog.record_tuples
