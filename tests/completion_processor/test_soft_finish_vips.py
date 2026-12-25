"""CompletionProcessor soft-finish: which VIP facts the leaderboard and the standings poll support.

Every board here is ranked, so what the message claims depends on how much of the field is visible
and on the last standings poll.
"""

import pytest

from dk_results.persistence.contestdatabase import ContestDatabase, VipCashStatus

VIPS = ["Ann", "Bob", "Cy"]


@pytest.fixture
def row():
    def build(user, rank, points, cash=0, **extra):
        return {
            "userName": user,
            "rank": rank,
            "fantasyPoints": points,
            "timeRemaining": 0,
            "winningValue": cash,
            **extra,
        }

    return build


@pytest.fixture
def vip_lines(run_soft_finish, leaderboard, detail, conn, scenario, insert_contest):
    def run(*rows, poll=None, entries=90, last_paid=(2, 50), **kwargs):
        """The message's VIP bullets for a board whose last paid entry is ``last_paid`` (rank, points).

        ``poll`` is the stored standings poll: ``(cash line rank, points, [(vip, points), ...])``.
        """
        insert_contest(dk_id=scenario.dk_id, name=scenario.name, status="LIVE")
        if poll is not None:
            rank, points, statuses = poll
            ContestDatabase.from_connection(conn).persist_standings_cash_snapshot(
                scenario.dk_id, rank, points, [VipCashStatus(name, 9, score) for name, score in statuses]
            )
        payload = leaderboard(
            last_winning={"timeRemaining": 0, "rank": last_paid[0], "fantasyPoints": last_paid[1]}, rows=list(rows)
        )
        sender = run_soft_finish(
            payload=payload, seed=False, vips=VIPS, contest_detail=detail(status="LIVE", entries=entries), **kwargs
        )
        [message] = sender.messages
        return message.splitlines()[2:-1]

    return run


def test_ranks_margins_payouts_and_misses_with_a_final_poll(vip_lines, row):
    lines = vip_lines(
        row("Bob", 2, 50, cash=4.28),
        row("Ann", 1, 60.5, cash=50),
        row("x", 3, 40),
        poll=(2, 50.0, [("Ann", 60.5), ("Bob", 50.0), ("Cy", 12.25)]),
    )
    assert lines == [
        "• ⭐ VIPs cashed (2 of 3)",
        r"   1\. Ann: 60.50 (+10.50), $50",
        r"   2\. Bob: 50.00 (+0.00), $4.28",
        "• ❌ Missed: Cy (-37.75)",
    ]


@pytest.mark.parametrize(
    "poll",
    [(2, 48.0, [("Ann", 60), ("Cy", 12)]), (2, 50.0, [("Ann", 58), ("Cy", 12)])],
    ids=["older-cash-line", "older-vip-score"],
)
def test_an_older_poll_names_an_unseen_miss_without_a_margin(vip_lines, row, poll):
    """Who entered cannot change after the start; a score can."""
    lines = vip_lines(row("Ann", 1, 60, cash=50), row("x", 2, 50, cash=50), row("Bob", 3, 49.5), poll=poll)
    assert lines == [
        "• ⭐ VIPs cashed (1 of 3)",
        r"   1\. Ann: 60.00 (+10.00), $50",
        "• ❌ Missed: Bob (-0.50), Cy",
    ]


@pytest.mark.parametrize("poll", [None, (None, None, [])], ids=["never-polled", "no-cash-line-yet"])
def test_without_a_usable_poll_a_partial_field_makes_no_claim_about_misses(vip_lines, row, poll):
    lines = vip_lines(row("Ann", 1, 60, cash=50), row("x", 2, 50, cash=50), row("Bob", 3, 49.5), poll=poll)
    assert lines == ["• ⭐ VIPs cashed", r"   1\. Ann: 60.00 (+10.00), $50"]


def test_the_whole_field_needs_no_poll(vip_lines, row):
    lines = vip_lines(
        row("Ann", 1, 60, cash=50), row("x", 2, 50, cash=50), row("Cy", 3, 20), row("Bob", 4, 49.5), entries=4
    )
    assert lines[0] == "• ⭐ VIPs cashed (1 of 3)"
    assert lines[2:] == ["• ❌ Missed: Bob (-0.50), Cy (-30.00)"]


def test_a_whole_field_where_everyone_is_paid_is_complete(vip_lines, row):
    lines = vip_lines(row("Ann", 1, 60, cash=50), row("x", 2, 50, cash=50), entries=2)
    assert lines == ["• ⭐ VIPs cashed (1 of 1)", r"   1\. Ann: 60.00 (+10.00), $50"]


@pytest.mark.parametrize(
    "ranks",
    [(1, 2), (1, 2, 2), (1, 4), (1, None, 3)],
    ids=["stops-at-the-last-paid", "stops-in-a-tie-at-the-last-paid", "skips-ranks", "missing-rank"],
)
def test_a_board_that_may_hide_a_paid_row_keeps_the_caveat_and_claims_no_miss(vip_lines, row, ranks):
    others = [row(f"x{i}", rank, 50) for i, rank in enumerate(ranks[1:])]
    poll = (2, 50.0, [("Ann", 60), ("Cy", 12)])
    lines = vip_lines(row("Ann", ranks[0], 60, cash=50), *others, poll=poll)
    assert lines == ["• ⭐ VIPs cashed (visible rows)", r"   1\. Ann: 60.00 (+10.00), $50"]


def test_a_vip_with_several_entries_is_one_line_and_one_vip(vip_lines, row):
    """Best cashed entry plus the rest; a losing entry of a cashed VIP, or a repeated row, adds nothing."""
    lines = vip_lines(
        row("Ann", 2, 55, cash=20, entryKey="b"),
        row("Ann", 1, 60, cash=50, entryKey="a"),
        row("Ann", 1, 60, cash=50, entryKey="a"),
        row("Ann", 3, 40, entryKey="c"),
        row("Bob", 5, 30, entryKey="d"),
        row("Bob", 4, 35, entryKey="e"),
        entries=5,
    )
    assert lines == [
        "• ⭐ VIPs cashed (1 of 2)",
        r"   1\. Ann: 60.00 (+10.00), $50 (+1 more cashed, $70 total)",
        "• ❌ Missed: Bob (-15.00)",
    ]


def test_a_non_cash_winner_is_neither_cashed_nor_missed(vip_lines, row):
    lines = vip_lines(row("Ann", 1, 60), row("x", 2, 50, cash=5), row("Bob", 3, 40), entries=3)
    assert lines == ["• ⭐ VIPs cashed (0 of 2)", "• ❌ Missed: Bob (-10.00)"]


def test_a_changed_rank_payout_or_miss_does_not_resend(run_soft_finish, leaderboard, row, stored_events, scenario):
    """The stored key is unchanged by the facts added to the text, so nothing already announced repeats."""
    last = {"timeRemaining": 0, "rank": 2, "fantasyPoints": 50}
    first = leaderboard(last_winning=last, rows=[row("Ann", 1, 60, cash=50), row("x", 3, 1)])
    later = leaderboard(last_winning=last, rows=[row("Ann", 2, 59, cash=40), row("x", 1, 60), row("Bob", 3, 2)])
    assert len(run_soft_finish(payload=first, vips=VIPS).messages) == 1
    assert run_soft_finish(payload=later, vips=VIPS, seed=False).messages == []
    assert len(stored_events(scenario.dk_id)) == 1
