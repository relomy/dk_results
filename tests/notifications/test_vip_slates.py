"""Days with more than one draft group: the slates `!upcoming` adds, and what the scan reads for them."""

import pytest

from dk_results.domain.sport import NBASport
from dk_results.notifications.vip_scan import pick_other_draft_groups, pick_upcoming_contest

pytestmark = pytest.mark.usefixtures("eastern")

LATE = "2026-12-27 22:00:00"


def _other(db, store, now) -> list[int]:
    listed = pick_upcoming_contest(db, store, NBASport, now)
    assert listed is not None
    return [row[0] for row in pick_other_draft_groups(db, store, NBASport, now, listed)]


@pytest.mark.parametrize("groups", [(1, 1), (1, 2)], ids=["one-slate", "two-slates"])
@pytest.mark.parametrize("vips", [(), (1,), (2,), (1, 2)], ids=["neither", "first", "second", "both"])
def test_the_alerts_pick_does_not_depend_on_the_draft_groups(
    db, store, at, add_contest, scan, make_entrants, vips, groups
):
    add_contest(1, draft_group=groups[0])
    add_contest(2, draft_group=groups[1], start=LATE)
    scan(make_entrants({dk_id: [("vipone",)] for dk_id in vips}), at(12))

    picked = pick_upcoming_contest(db, store, NBASport, at(12))

    assert picked is not None
    assert picked[0] == (2 if vips == (2,) else 1)
    marked = [row[0] for row in db.conn.execute("SELECT dk_id FROM contests WHERE vip_followed")]
    assert marked == ([picked[0]] if vips else [])


def test_each_draft_group_is_read_up_to_its_first_vip(db, store, at, add_contest, scan, make_entrants):
    add_contest(1, draft_group=1)
    add_contest(2, draft_group=1, fee=2)
    add_contest(3, draft_group=2, start=LATE)
    add_contest(4, draft_group=2, start=LATE, fee=2)
    entrants = make_entrants({1: [("vipone",)], 3: [("x",)], 4: [("viptwo",)]})

    scan(entrants, at(12))

    assert entrants.read() == [1, 3, 4]
    assert _other(db, store, at(12)) == [4]


def test_a_cheap_slate_is_listed_only_with_a_vip(db, store, at, add_contest, scan, make_entrants):
    add_contest(1, draft_group=1)
    add_contest(2, draft_group=2, start=LATE, fee=1)
    scan(make_entrants(), at(12))
    assert _other(db, store, at(12)) == []

    scan(make_entrants({2: [("vipone",)]}), at(14))
    # The VIP's slate is now the sport's pick, and the first one is listed beside it.
    assert _other(db, store, at(14)) == [1]


def test_slates_the_alerts_can_pick_are_read_first(db, store, at, add_contest, scan, make_entrants):
    """Never-read contests of another slate must not push an alerts contest out of the run's budget."""
    add_contest(1, draft_group=1)
    add_contest(2, draft_group=1, fee=2)
    entrants = make_entrants({1: [("vipone",)]})
    scan(entrants, at(12))
    add_contest(3, draft_group=2, start=LATE)
    slow = make_entrants({1: [("vipone",)], 3: [("x",)]}, seconds=200)

    scan(slow, at(13), monotonic=lambda: slow.elapsed)

    assert slow.read() == [1]


def test_no_other_slate_once_the_first_game_has_locked(db, store, at, add_contest):
    add_contest(1, draft_group=1)
    add_contest(2, draft_group=2, start=LATE)
    assert _other(db, store, at(20)) == []


def test_later_days_add_no_slates(db, store, at, add_contest):
    add_contest(1, draft_group=1, start="2026-12-28 19:00:00")
    add_contest(2, draft_group=2, start="2026-12-28 22:00:00")
    assert _other(db, store, at(12)) == []
