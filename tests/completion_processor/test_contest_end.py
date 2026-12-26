"""CompletionProcessor contest end: the soft-finish message is edited, or a new "ended" message sent."""

import datetime
import logging

import pytest

from dk_results.persistence.notification_store import NotificationStore, PendingContestEnd

SOFT = "⏳ Contest soft-finished"
ENDED = "🏁 Contest ended"
DK_LINK = "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/42#/>)"
LINKS_ONLY = f"{ENDED}: 🏀 NBA — Main Slate\n{DK_LINK}"


def _warned_about(records, dk_id):
    """Whether a warning or worse names the contest."""
    return any(record.levelno >= logging.WARNING and dk_id in (record.args or ()) for record in records)


def _results_text(heading, *, top="229.00", cashing="185.50", paid="10 of 90", margin="+43.50"):
    return "\n".join(
        [
            f"{heading}: 🏀 NBA — Main Slate",
            f"• 🏆 Top {top} | 💵 Cash line {cashing} | {paid} paid",
            "• ⭐ VIPs cashed (visible rows)",
            f"   FooBar: 229.00 ({margin}), $100",
            DK_LINK,
        ]
    )


@pytest.fixture
def final_board(leaderboard, cashed_row):
    def build(*, top=229, cashing=185.5, users=("FooBar",)):
        return leaderboard(
            leader={"timeRemaining": 0, "fantasyPoints": top},
            last_winning={"timeRemaining": 0, "fantasyPoints": cashing},
            rows=[cashed_row(user) for user in users],
        )

    return build


@pytest.fixture
def contest(conn, sender, scenario, insert_contest, record, detail, final_board, make_results, make_processor):
    """One LIVE contest, taken through soft-finish polls and then its end, all recorded on ``sender``."""

    class Contest:
        def __init__(self):
            insert_contest(dk_id=scenario.dk_id, name=scenario.name, start_date=scenario.started, status="LIVE")

        def announced_live(self):
            record(scenario.dk_id, "live")

        def run(self, status, board, *, entries=90, **kwargs):
            results = make_results(detail=detail(status=status, entries=entries), leaderboard=board)
            make_processor(results=results, sender=sender, vips=["FooBar", "Other"], **kwargs).run(conn)

        def soft_finish(self, **board):
            self.run("LIVE", final_board(**board))

        def end(self, board=None, *, status="COMPLETED", **kwargs):
            self.run(status, final_board() if board is None else board, **kwargs)

    return Contest()


# ── Unchanged results: the soft-finish message is edited ─────────────────────


def test_unchanged_results_edit_the_soft_finish_message(contest, sender, scenario, stored_events):
    contest.announced_live()
    contest.soft_finish()

    contest.end(entries=95)

    assert sender.messages == [_results_text(SOFT)]
    assert sender.edits == [("1", _results_text(ENDED, paid="10 of 95"))]
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_an_ended_contest_is_edited_once(contest, sender):
    contest.announced_live()
    contest.soft_finish()
    contest.end()

    contest.end()

    assert sender.messages == [_results_text(SOFT)]
    assert sender.edits == [("1", _results_text(ENDED))]


def test_only_the_latest_soft_finish_message_is_edited(contest, sender, final_board):
    contest.announced_live()
    contest.soft_finish()
    contest.soft_finish(top=230)

    contest.end(final_board(top=230))

    assert sender.messages == [_results_text(SOFT), _results_text(f"{SOFT} (updated)", top="230.00")]
    assert sender.edits == [("2", _results_text(ENDED, top="230.00"))]


# ── Changed results: a new message with the full final results ───────────────


@pytest.mark.parametrize(
    ("board", "shown"),
    [({"top": 231}, {"top": "231.00"}), ({"cashing": 190}, {"cashing": "190.00", "margin": "+39.00"})],
    ids=["top-score", "cash-line"],
)
def test_changed_scores_post_the_final_results(contest, sender, final_board, scenario, stored_events, board, shown):
    contest.announced_live()
    contest.soft_finish()

    contest.end(final_board(**board))

    assert sender.messages == [_results_text(SOFT), _results_text(ENDED, **shown)]
    assert sender.edits == []
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_payouts_to_others_only_still_count_as_changed_results(contest, sender, final_board):
    contest.announced_live()
    contest.soft_finish()

    contest.end(final_board(users=("stranger",)))

    nobody = "\n".join(
        [
            f"{ENDED}: 🏀 NBA — Main Slate",
            "• 🏆 Top 229.00 | 💵 Cash line 185.50 | 10 of 90 paid",
            "• ⭐ VIPs cashed (visible rows): none",
            DK_LINK,
        ]
    )
    assert sender.messages == [_results_text(SOFT), nobody]
    assert sender.edits == []


def test_changed_cashed_vips_post_the_final_results(contest, sender, final_board):
    contest.announced_live()
    contest.soft_finish()

    contest.end(final_board(users=("FooBar", "Other")))

    both = "\n".join(
        [
            f"{ENDED}: 🏀 NBA — Main Slate",
            "• 🏆 Top 229.00 | 💵 Cash line 185.50 | 10 of 90 paid",
            "• ⭐ VIPs cashed (visible rows)",
            "   FooBar: 229.00 (+43.50), $100",
            "   Other: 229.00 (+43.50), $100",
            DK_LINK,
        ]
    )
    assert sender.messages == [_results_text(SOFT), both]
    assert sender.edits == []


def test_a_failed_results_post_gets_the_links_only_message(
    contest, sender, final_board, scenario, stored_events, caplog
):
    contest.announced_live()
    contest.soft_finish()
    sender.post_errors = [TimeoutError("slow")]

    contest.end(final_board(top=231))

    assert sender.messages == [_results_text(SOFT), LINKS_ONLY]
    assert sender.edits == []
    assert stored_events(scenario.dk_id)[-1] == "completed"
    assert _warned_about(caplog.records, scenario.dk_id)


def test_a_failed_results_post_without_a_live_notification_sends_nothing(
    contest, sender, final_board, scenario, stored_events
):
    contest.soft_finish()
    sender.post_errors = [TimeoutError("slow")]

    contest.end(final_board(top=231))

    assert sender.messages == [_results_text(SOFT)]
    assert "completed" not in stored_events(scenario.dk_id)


def test_a_failed_updated_send_leaves_the_older_message_to_be_edited(contest, sender):
    contest.announced_live()
    contest.soft_finish()
    sender.post_errors = [TimeoutError("slow")]
    contest.soft_finish(top=230)

    contest.end()

    assert sender.messages == [_results_text(SOFT)]
    assert sender.edits == [("1", _results_text(ENDED))]


# ── Unusable standings: only the heading changes ─────────────────────────────


@pytest.mark.parametrize(
    "board",
    [
        RuntimeError("leaderboard down"),
        {},
        {
            "leader": {"timeRemaining": 4, "fantasyPoints": 1},
            "lastWinningEntry": {"timeRemaining": 0, "fantasyPoints": 1},
            "leaderBoard": [{"timeRemaining": 0}],
        },
        {
            "leader": {"timeRemaining": 0},
            "lastWinningEntry": {"timeRemaining": 0},
            "leaderBoard": [{"timeRemaining": 0}],
        },
        {
            "leader": {"timeRemaining": 0, "fantasyPoints": 229},
            "lastWinningEntry": {"timeRemaining": 0, "fantasyPoints": 185.5},
            "leaderBoard": [{"userName": "FooBar", "timeRemaining": 0, "fantasyPoints": 229, "winningValue": 0}],
        },
    ],
    ids=["fetch-fails", "empty", "unfinished", "no-scores", "no-payouts"],
)
def test_unusable_standings_change_only_the_heading(contest, sender, board, scenario, stored_events, caplog):
    contest.announced_live()
    contest.soft_finish()

    contest.end(board)

    if isinstance(board, Exception):
        assert _warned_about(caplog.records, scenario.dk_id)

    assert sender.messages == [_results_text(SOFT)]
    assert sender.edits == [("1", _results_text(ENDED))]
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_a_heading_only_edit_drops_the_updated_marker(contest, sender):
    contest.announced_live()
    contest.soft_finish()
    contest.soft_finish(top=230)

    contest.end({})

    assert sender.edits == [("2", _results_text(ENDED, top="230.00"))]


# ── The links-only message ───────────────────────────────────────────────────


def test_a_soft_finish_without_a_stored_message_id_gets_the_links_only_message(contest, sender, record, scenario):
    contest.announced_live()
    record(scenario.dk_id, "soft_finish:sent-before-ids-were-stored")

    contest.end()

    assert sender.messages == [LINKS_ONLY]
    assert sender.edits == []


def test_a_cancelled_contest_gets_the_links_only_message(contest, sender):
    contest.announced_live()
    contest.soft_finish()

    contest.end(status="CANCELLED")

    assert sender.messages == [_results_text(SOFT), LINKS_ONLY]
    assert sender.edits == []


@pytest.mark.parametrize(
    ("earlier", "soft_finishes"),
    [
        (False, [_results_text(SOFT, top="230.00")]),
        (True, [_results_text(SOFT), _results_text(f"{SOFT} (updated)", top="230.00")]),
    ],
    ids=["only-message", "after-a-single-message"],
)
def test_a_split_soft_finish_gets_the_links_only_message(contest, sender, earlier, soft_finishes):
    contest.announced_live()
    if earlier:
        contest.soft_finish()
    sender.split = True
    contest.soft_finish(top=230)

    contest.end()

    assert sender.messages == [*soft_finishes, LINKS_ONLY]
    assert sender.edits == []


@pytest.mark.parametrize("board", [None, {}], ids=["full-results", "heading-only"])
def test_a_failed_edit_gets_the_links_only_message(contest, sender, board, scenario, stored_events, caplog):
    contest.announced_live()
    contest.soft_finish()
    sender.edit_error = RuntimeError("Unknown Message")

    contest.end(board)

    assert sender.messages == [_results_text(SOFT), LINKS_ONLY]
    assert _warned_about(caplog.records, scenario.dk_id)
    assert stored_events(scenario.dk_id)[-1] == "completed"


# ── A contest never announced as live ────────────────────────────────────────


def test_a_soft_finish_message_is_edited_without_a_live_notification(contest, sender, scenario, stored_events):
    contest.soft_finish()

    contest.end()

    assert sender.edits == [("1", _results_text(ENDED))]
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_changed_results_are_posted_without_a_live_notification(contest, sender, final_board):
    contest.soft_finish()

    contest.end(final_board(top=231))

    assert sender.messages == [_results_text(SOFT), _results_text(ENDED, top="231.00")]


@pytest.mark.parametrize("status", ["COMPLETED", "CANCELLED"])
def test_no_links_only_message_without_a_live_notification(contest, sender, status, scenario, stored_events):
    contest.soft_finish()
    sender.edit_error = RuntimeError("Unknown Message")

    contest.end(status=status)

    assert sender.messages == [_results_text(SOFT)]
    assert "completed" not in stored_events(scenario.dk_id)


# ── Presence ─────────────────────────────────────────────────────────────────


def test_absent_vips_skip_the_edit(contest, sender, make_presence, scenario, stored_events):
    contest.announced_live()
    contest.soft_finish()

    contest.end(presence=make_presence("absent"))

    assert sender.messages == [_results_text(SOFT)]
    assert sender.edits == []
    assert "completed" not in stored_events(scenario.dk_id)


# ── A failed announcement is retried on later runs ───────────────────────────

FIRST_SEEN = datetime.datetime(2030, 1, 1, 12, 0, tzinfo=datetime.UTC)


def _later(minutes):
    return FIRST_SEEN + datetime.timedelta(minutes=minutes)


def _break_every_send(sender):
    sender.edit_error = RuntimeError("Discord outage")
    sender.post_errors = [RuntimeError("Discord outage")]


def _recover(sender):
    sender.edit_error = None


def test_an_ended_announcement_that_failed_is_sent_on_a_later_run(contest, sender, scenario, stored_events, caplog):
    contest.announced_live()
    contest.soft_finish()
    _break_every_send(sender)
    contest.end(now=FIRST_SEEN)
    assert sender.edits == []
    assert "completed" not in stored_events(scenario.dk_id)
    # The failed edit also warns, so pick out the warning that says the ended message could not be sent.
    assert any(
        record.levelno == logging.WARNING and "ended message" in record.msg and scenario.dk_id in record.args
        for record in caplog.records
    )

    _recover(sender)
    contest.end(now=_later(10))
    contest.end(now=_later(20))

    assert sender.edits == [("1", _results_text(ENDED))]
    assert sender.messages == [_results_text(SOFT)]
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_a_retry_follows_the_same_rules_as_the_first_attempt(contest, sender, final_board):
    contest.announced_live()
    contest.soft_finish()
    _break_every_send(sender)
    contest.end(now=FIRST_SEEN)

    _recover(sender)
    contest.end(final_board(top=231), now=_later(10))

    assert sender.messages == [_results_text(SOFT), _results_text(ENDED, top="231.00")]
    assert sender.edits == []


def test_a_retry_sends_the_links_only_message_when_the_edit_still_fails(contest, sender, scenario, stored_events):
    contest.announced_live()
    contest.soft_finish()
    _break_every_send(sender)
    contest.end(now=FIRST_SEEN)

    contest.end(now=_later(10))

    assert sender.messages == [_results_text(SOFT), LINKS_ONLY]
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_retries_stop_two_hours_after_the_contest_was_first_seen_ended(contest, sender, scenario, caplog):
    contest.announced_live()
    contest.soft_finish()
    _break_every_send(sender)
    contest.end(now=FIRST_SEEN)
    _recover(sender)
    caplog.clear()

    contest.end(now=_later(121))

    assert sender.edits == []
    assert any(record.levelno == logging.WARNING and scenario.dk_id in record.args for record in caplog.records)
    contest.end(now=_later(131))
    assert sender.edits == []


def test_a_retry_still_runs_at_the_two_hour_mark(contest, sender):
    contest.announced_live()
    contest.soft_finish()
    _break_every_send(sender)
    contest.end(now=FIRST_SEEN)
    _recover(sender)

    contest.end(now=_later(120))

    assert sender.edits == [("1", _results_text(ENDED))]


def test_a_skipped_announcement_is_not_retried(contest, sender, make_presence, scenario, stored_events):
    contest.announced_live()
    contest.soft_finish()
    contest.end(presence=make_presence("absent"), now=FIRST_SEEN)

    contest.end(now=_later(10))

    assert sender.edits == []
    assert "completed" not in stored_events(scenario.dk_id)


@pytest.mark.parametrize(
    ("board", "messages", "edits"),
    [
        ({}, [_results_text(SOFT)], [("1", _results_text(ENDED))]),
        ({"top": 231}, [_results_text(SOFT), _results_text(ENDED, top="231.00")], []),
    ],
    ids=["edit", "changed-results-post"],
)
def test_a_failed_send_is_retried_without_a_live_notification(
    contest, sender, final_board, scenario, stored_events, board, messages, edits
):
    contest.soft_finish()
    _break_every_send(sender)
    contest.end(final_board(**board), now=FIRST_SEEN)
    assert sender.messages == [_results_text(SOFT)]
    assert "completed" not in stored_events(scenario.dk_id)

    _recover(sender)
    sender.post_errors = []
    contest.end(final_board(**board), now=_later(10))

    assert sender.messages == messages
    assert sender.edits == edits
    assert stored_events(scenario.dk_id)[-1] == "completed"


def test_a_contest_with_no_soft_finish_or_live_notification_stays_silent(contest, sender):
    contest.end(now=FIRST_SEEN)
    # Had it stayed pending, this would let the retry send the links-only message.
    contest.announced_live()

    contest.end(now=_later(10))

    assert sender.messages == []
    assert sender.edits == []


def test_a_contest_without_a_soft_finish_message_is_retried(contest, sender):
    contest.announced_live()
    sender.post_errors = [RuntimeError("Discord outage")]
    contest.end(now=FIRST_SEEN)
    assert sender.messages == []

    contest.end(now=_later(10))

    assert sender.messages == [LINKS_ONLY]


def test_a_cancelled_contest_is_retried_with_the_links_only_message(contest, sender):
    contest.announced_live()
    contest.soft_finish()
    sender.post_errors = [RuntimeError("Discord outage")]
    contest.end(status="CANCELLED", now=FIRST_SEEN)
    assert sender.messages == [_results_text(SOFT)]

    contest.end(status="CANCELLED", now=_later(10))

    assert sender.messages == [_results_text(SOFT), LINKS_ONLY]
    assert sender.edits == []


def test_pending_ends_are_retried_after_this_runs_contests(
    conn, sender, scenario, insert_contest, record, bare_text, detail, make_results, make_processor
):
    insert_contest(
        dk_id=scenario.dk_id, name=scenario.name, start_date=scenario.started, status="COMPLETED", completed=1
    )
    insert_contest(dk_id=7, name="Later", start_date=scenario.started, status="LIVE")
    record(scenario.dk_id, "live")
    record(7, "live")
    NotificationStore(conn).mark_end_pending(
        PendingContestEnd(scenario.dk_id, FIRST_SEEN, scenario.name, scenario.started, "NBA")
    )
    results = make_results(detail=detail(status="COMPLETED"))

    make_processor(results=results, sender=sender, now=_later(10)).run(conn)

    assert sender.messages == [bare_text(ENDED, name="Later", dk_id=7), LINKS_ONLY]


def test_a_contest_that_ended_before_retries_existed_is_not_announced(
    conn, sender, scenario, insert_contest, detail, make_results, make_processor, leaderboard
):
    insert_contest(
        dk_id=scenario.dk_id, name=scenario.name, start_date=scenario.started, status="COMPLETED", completed=1
    )
    results = make_results(detail=detail(status="COMPLETED"), leaderboard=leaderboard(leader={"timeRemaining": 0}))

    make_processor(results=results, sender=sender, now=FIRST_SEEN).run(conn)

    assert sender.messages == []
    assert sender.edits == []


def test_an_unreadable_pending_row_does_not_stop_the_contest_sync(
    conn, sender, scenario, insert_contest, detail, make_results, make_processor, leaderboard, caplog
):
    insert_contest(dk_id=scenario.dk_id, name=scenario.name, start_date=scenario.started, status="LIVE")
    NotificationStore(conn)
    conn.execute("INSERT INTO contest_end_pending VALUES (999, 'garbage', 'n', 's', 'NBA')")
    conn.commit()
    results = make_results(detail=detail(status="COMPLETED"), leaderboard=leaderboard())

    make_processor(results=results, sender=sender, now=FIRST_SEEN).run(conn)

    status = conn.execute("SELECT status FROM contests WHERE dk_id=?", (scenario.dk_id,)).fetchone()[0]
    assert status == "COMPLETED"
    assert any(record.levelno == logging.ERROR and 999 in record.args for record in caplog.records)
