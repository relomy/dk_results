"""CompletionProcessor live and soft-finish alerts follow the contest with a VIP, also when the pick moves."""

import datetime

from dk_results.persistence.notification_store import NotificationStore, VipScan


def _kinds(stored_events, dk_id: int) -> list[str]:
    return [event.split(":")[0] for event in stored_events(dk_id)]


def test_alerts_follow_the_vip_pick_as_it_moves(
    conn, sender, insert_contest, detail, leaderboard, make_results, make_presence, make_processor, stored_events
):
    def add(dk_id, fee, *, vip):
        insert_contest(dk_id=dk_id, name=f"Contest{dk_id}", entry_fee=fee, draft_group=dk_id)
        if vip:
            stamp = datetime.datetime(2023, 12, 31, 23, 55)
            NotificationStore(conn).save_vip_scan(dk_id, VipScan(("FooBar",), True, 1, stamp, stamp))

    def run(results):
        make_processor(
            results=results,
            sender=sender,
            presence=make_presence("present", by_id={1: "absent"}),
            vips=["FooBar"],
        ).run(conn)

    live = make_results(detail=detail(status="LIVE"), leaderboard=leaderboard())
    add(1, 25, vip=False)
    add(2, 2, vip=True)
    run(live)

    # The VIP contest, not the dearer one, is announced and summarised.
    assert _kinds(stored_events, 1) == []
    assert _kinds(stored_events, 2) == ["live", "soft_finish"]

    add(3, 50, vip=True)
    run(live)
    run(live)

    # A dearer VIP contest takes over: it gets its own alerts once, and nothing is repeated.
    assert _kinds(stored_events, 2) == ["live", "soft_finish"]
    assert _kinds(stored_events, 3) == ["live", "soft_finish"]
    assert len(sender.messages) == 4

    finished = detail(status="COMPLETED")
    run(make_results(detail=detail(status="LIVE"), details_by_id={2: finished, 3: finished}, leaderboard=leaderboard()))

    # With both finished the pick falls back: no late "started" alert, and no summary without a VIP.
    assert _kinds(stored_events, 1) == []
