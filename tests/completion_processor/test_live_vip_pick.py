"""CompletionProcessor live and soft-finish alerts follow the VIP contest marked at lock."""

import datetime
from zoneinfo import ZoneInfo

import pytest

EASTERN = ZoneInfo("America/New_York")


def _kinds(stored_events, dk_id: int) -> list[str]:
    return [event.split(":")[0] for event in stored_events(dk_id) if not event.startswith("warning")]


@pytest.fixture
def make_results_with_entrants(make_results):
    """``StubResults`` that also serves one entrant page per contest, from ``entrants``."""

    def build(entrants: dict[int, str], **kwargs):
        results = make_results(**kwargs)

        def page(contest_id, page_no, timeout=None, session=None):
            name = entrants.get(contest_id) if page_no == 1 else None
            return f'<div data-un="{name}"></div>' if name else ""

        results.get_contest_entrants_page = page
        return results

    return build


def test_alerts_follow_the_followed_contest_as_the_pick_moves(
    conn,
    sender,
    insert_contest,
    detail,
    leaderboard,
    make_results_with_entrants,
    make_presence,
    make_processor,
    stored_events,
):
    def add(dk_id, fee, start):
        insert_contest(dk_id=dk_id, name=f"Contest{dk_id}", entry_fee=fee, draft_group=dk_id, start_date=start)

    def run(results, *at):
        make_processor(
            results=results,
            sender=sender,
            presence=make_presence("present", by_id={1: "absent"}),
            vips=["FooBar"],
            now=datetime.datetime(2026, 12, 27, *at, tzinfo=EASTERN),
        ).run(conn)

    entrants = {2: "FooBar"}
    upcoming = make_results_with_entrants(entrants, detail=detail(status="UPCOMING"))
    live = make_results_with_entrants(entrants, detail=detail(status="LIVE"), leaderboard=leaderboard())
    add(1, 25, "2026-12-27 13:00:00")
    add(2, 2, "2026-12-27 13:00:00")

    # Before lock the VIP contest is the pick; after it, it is announced rather than the dearer one.
    run(upcoming, 10, 0)
    run(live, 13, 5)
    assert _kinds(stored_events, 1) == []
    assert _kinds(stored_events, 2) == ["live", "soft_finish"]

    # A later VIP contest locks while the first still runs: the sport stays with the first.
    entrants[3] = "FooBar"
    add(3, 50, "2026-12-27 16:00:00")
    run(upcoming, 14, 0)
    run(live, 16, 5)
    assert _kinds(stored_events, 3) == []

    # The first finishes, and the soft-finish summary moves to the second. Its start has passed, so
    # no late "started" alert goes out.
    finished = detail(status="COMPLETED")
    over = make_results_with_entrants(
        entrants, detail=detail(status="LIVE"), details_by_id={2: finished}, leaderboard=leaderboard()
    )
    run(over, 18, 0)
    run(over, 18, 10)
    assert _kinds(stored_events, 2) == ["live", "soft_finish", "completed"]
    assert _kinds(stored_events, 3) == ["soft_finish"]
