"""CompletionProcessor starting-soon warnings: the VIPs named and the contest picked for them."""

import datetime

from dk_results.notifications.vip_presence import VIP_UNKNOWN, VIP_UNKNOWN_CAPPED

START = "2099-06-01 20:00:00"


def _at(**delta) -> datetime.datetime:
    return datetime.datetime(2099, 6, 1, 20, 0) - datetime.timedelta(**delta)


class Entrants:
    """A ContestResultsPort that only serves entrant pages: ``contests`` maps an id to its pages."""

    def __init__(self, contests: dict[int, list]) -> None:
        self.contests = contests

    def get_contest_entrants_page(self, contest_id, page_no, timeout=None, session=None):
        pages = self.contests.get(contest_id, [])
        page = pages[page_no - 1] if page_no <= len(pages) else ""
        if isinstance(page, Exception):
            raise page
        return page

    def get_contest_detail(self, dk_id, timeout=None):
        return {"contestDetail": {"contestStateDetail": "UPCOMING"}}

    def get_leaderboard(self, contest_id, timeout=None, session=None):
        return {}


def _page(*names: str) -> str:
    return "".join(f'<div data-un="{name}"></div>' for name in names)


def test_the_warning_names_every_vip(conn, sender, insert_contest, make_processor):
    insert_contest(start_date=START)
    processor = make_processor(
        results=Entrants({1: [_page("vip_one"), _page("viptwo")]}),
        sender=sender,
        vips=["Vip_One", "VipTwo"],
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert sender.messages[0].splitlines()[2] == "• 👥 VIPs in: Vip\\_One, VipTwo"


def test_a_cut_short_read_says_at_least(conn, sender, insert_contest, make_processor):
    insert_contest(start_date=START)
    processor = make_processor(
        results=Entrants({1: [_page("viptwo"), RuntimeError("boom")]}),
        sender=sender,
        vips=["VipTwo"],
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert "• 👥 VIPs in at least: VipTwo" in sender.messages[0].splitlines()


def test_names_nobody_has_reread_for_hours_say_at_least(conn, sender, insert_contest, make_processor):
    insert_contest(start_date=START)
    entrants = Entrants({1: [_page("viptwo")]})

    def run(minutes):
        make_processor(
            results=entrants, sender=sender, vips=["VipTwo"], warning_schedule=[25], now=_at(minutes=minutes)
        ).run(conn)

    run(180)
    entrants.contests[1] = [RuntimeError("boom")]
    run(20)
    assert "• 👥 VIPs in at least: VipTwo" in sender.messages[0].splitlines()


def test_a_failed_read_sends_what_the_gate_allows_without_names(
    conn, sender, insert_contest, make_processor, make_presence
):
    insert_contest(start_date=START)
    processor = make_processor(
        results=Entrants({1: [RuntimeError("boom")]}),
        sender=sender,
        presence=make_presence(VIP_UNKNOWN_CAPPED),
        vips=["VipTwo"],
        warning_schedule=[25],
        now=_at(minutes=20),
    )
    processor.run(conn)
    assert len(sender.messages) == 1
    assert "VIPs" not in sender.messages[0]


def test_the_gate_still_suppresses(conn, sender, insert_contest, make_processor, make_presence, stored_events):
    insert_contest(start_date=START)
    processor = make_processor(
        results=Entrants({}),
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
    conn, sender, insert_contest, make_processor
):
    insert_contest(dk_id=1, name="Dear", start_date=START, entry_fee=25)
    insert_contest(dk_id=2, name="Cheap", start_date=START, entry_fee=2)
    entrants = Entrants({1: [_page("x")], 2: [_page("viptwo")]})

    def run(minutes):
        make_processor(
            results=entrants, sender=sender, vips=["VipTwo"], warning_schedule=[60, 30, 15], now=_at(minutes=minutes)
        ).run(conn)

    run(29)
    entrants.contests[1] = [_page("viptwo")]
    run(14)
    run(9)
    assert [message.splitlines()[0] for message in sender.messages] == [
        "Contest starting soon (30m): 🏀 NBA — Cheap",
        "Contest starting soon (15m): 🏀 NBA — Dear",
    ]
