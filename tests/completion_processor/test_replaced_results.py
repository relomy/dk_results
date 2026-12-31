"""CompletionProcessor results messages: a newer one is posted first, then the one it replaces is deleted."""

import datetime
import logging

import pytest

from dk_results.persistence.notification_store import NotificationStore, ResultsMessage

FIRST_SEEN = datetime.datetime(2030, 1, 1, 12, 0, tzinfo=datetime.UTC)


@pytest.fixture
def saved_id(conn, scenario):
    def read():
        message = NotificationStore(conn).get_results_message(scenario.dk_id)
        assert message is not None
        return message.message_id

    return read


def test_each_updated_soft_finish_replaces_the_one_before(contest, sender, saved_id):
    contest.soft_finish()
    contest.soft_finish(top=230)
    contest.soft_finish(top=231)

    assert len(sender.messages) == 3
    assert sender.deletes == ["1", "2"]
    assert saved_id() == "3"


def test_changed_final_results_replace_the_soft_finish_message(contest, sender, final_board, conn, scenario):
    contest.soft_finish()

    contest.end(final_board(top=231))

    assert sender.deletes == ["1"]
    assert NotificationStore(conn).get_results_message(scenario.dk_id) == ResultsMessage(
        "2",
        "soft_finish:2c22344763135f3932b2cd1b6f1fd41278e787bf95590ff36e214ab7962de784",
        "🏁 Contest ended: 🏀 NBA — Main Slate\n"
        "• 🏆 Top 231.00 | 💵 Cash line 185.50 | 10 of 90 paid\n"
        "• ⭐ VIPs cashed (visible rows)\n"
        "   FooBar: 229.00 (+43.50), $100\n"
        "• 🔗 [DK](<https://www.draftkings.com/contest/gamecenter/42#/>)",
    )


def test_figures_that_change_back_are_posted_again(contest, sender, saved_id):
    contest.soft_finish()
    contest.soft_finish(top=230)

    contest.soft_finish()
    contest.soft_finish()

    assert len(sender.messages) == 3
    assert sender.messages[2].startswith("⏳ Contest soft-finished (updated)")
    assert "Top 229.00" in sender.messages[2]
    assert sender.deletes == ["1", "2"]
    assert saved_id() == "3"


def test_unchanged_results_delete_nothing(contest, sender, saved_id):
    contest.soft_finish()

    contest.end()

    assert sender.deletes == []
    assert saved_id() == "1"


def test_the_links_only_message_replaces_nothing(contest, sender, saved_id):
    contest.announced_live()
    contest.soft_finish()

    contest.end(status="CANCELLED")

    assert len(sender.messages) == 2
    assert sender.deletes == []
    assert saved_id() == "1"


def test_the_links_only_fallback_for_a_failed_results_post_replaces_nothing(contest, sender, final_board, saved_id):
    contest.announced_live()
    contest.soft_finish()
    sender.post_errors = [TimeoutError("slow")]

    contest.end(final_board(top=231))

    assert len(sender.messages) == 2
    assert sender.deletes == []
    assert saved_id() == "1"


def test_a_failed_post_keeps_the_old_message_until_a_later_one_gets_through(contest, sender, saved_id):
    contest.soft_finish()
    sender.post_errors = [TimeoutError("slow")]
    contest.soft_finish(top=230)
    assert sender.deletes == []
    assert saved_id() == "1"

    contest.soft_finish(top=230)

    assert sender.deletes == ["1"]
    assert saved_id() == "2"


def test_a_retried_ended_post_replaces_the_soft_finish_message(contest, sender, final_board, saved_id):
    contest.soft_finish()
    sender.post_errors = [TimeoutError("slow")]
    contest.end(final_board(top=231), now=FIRST_SEEN)
    assert sender.deletes == []

    contest.end(final_board(top=231), now=FIRST_SEEN + datetime.timedelta(minutes=10))

    assert sender.deletes == ["1"]
    assert saved_id() == "2"


def test_a_new_message_without_an_id_keeps_the_old_one(contest, sender, saved_id):
    contest.soft_finish()
    sender.split = True

    contest.soft_finish(top=230)

    assert sender.deletes == []
    assert saved_id() is None


@pytest.mark.parametrize("ended", [False, True], ids=["updated", "ended"])
def test_a_failed_delete_leaves_the_new_post_standing(
    contest, sender, final_board, saved_id, stored_events, scenario, caplog, ended
):
    contest.announced_live()
    contest.soft_finish()
    sender.delete_error = RuntimeError("Missing Access")

    for _ in range(2):
        if ended:
            contest.end(final_board(top=231))
        else:
            contest.soft_finish(top=231)

    assert len(sender.messages) == 2
    assert saved_id() == "2"
    assert ("completed" in stored_events(scenario.dk_id)) is ended
    assert any(record.levelno == logging.WARNING and "1" in record.args for record in caplog.records)


def test_a_new_message_that_cannot_be_saved_keeps_the_old_one(contest, sender, saved_id, conn, scenario, caplog):
    contest.soft_finish()
    conn.execute(
        "CREATE TRIGGER refuse BEFORE INSERT ON contest_soft_finish_messages BEGIN SELECT RAISE(ABORT, 'no'); END"
    )

    contest.soft_finish(top=230)

    assert len(sender.messages) == 2
    assert sender.deletes == []
    assert saved_id() == "1"
    contest.soft_finish(top=230)

    assert len(sender.messages) == 2
    assert any(record.levelno == logging.ERROR and scenario.dk_id in record.args for record in caplog.records)
