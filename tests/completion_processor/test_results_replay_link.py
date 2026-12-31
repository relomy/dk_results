"""Results messages link the replay when there is one, and the link changes nothing else."""

from types import SimpleNamespace

from dk_results.bot.discord_rest import CHUNK_LIMIT, DiscordRest
from dk_results.discord_announcements import CashedVip, SoftFinishSummary, build_soft_finish_announcement

DASHBOARD = "https://dash.example"
LINK = "[Replay](<https://dash.example/my-contests/42/replay>)"


def has(_dk_id):
    return True


def has_not(_dk_id):
    return False


def run(contest, *, replay, board=None, status="LIVE", final_board):
    contest.run(status, board or final_board(), dashboard_base_url=DASHBOARD, has_replay=replay)


def test_every_results_message_links_the_replay(contest, sender, scenario, final_board):
    run(contest, replay=has, final_board=final_board)
    run(contest, replay=has, board=final_board(top=230), final_board=final_board)
    run(contest, replay=has, board=final_board(top=231), status="COMPLETED", final_board=final_board)

    assert len(sender.messages) == 3
    for message in sender.messages:
        assert f"/gamecenter/{scenario.dk_id}#/>) | 🎞️ {LINK} | 📈 [Dashboard]" in message


def test_no_link_without_a_replay_or_a_dashboard(contest, sender, final_board):
    run(contest, replay=has_not, final_board=final_board)
    contest.run("LIVE", final_board(top=230), has_replay=has)

    assert len(sender.messages) == 2
    assert not any("Replay" in message for message in sender.messages)


def test_a_replay_that_appears_later_posts_nothing_more(contest, sender, final_board):
    run(contest, replay=has_not, final_board=final_board)
    run(contest, replay=has, final_board=final_board)

    assert len(sender.messages) == 1
    assert sender.edits == []


def test_the_ended_edit_adds_the_link(contest, sender, final_board):
    run(contest, replay=has_not, final_board=final_board)
    run(contest, replay=has, status="COMPLETED", final_board=final_board)

    assert len(sender.messages) == 1
    [(_, ended)] = sender.edits
    assert ended.startswith("🏁 Contest ended")
    assert LINK in ended


def test_an_edit_of_the_heading_alone_keeps_the_link(contest, sender, final_board, leaderboard):
    run(contest, replay=has, final_board=final_board)
    unreadable = leaderboard(leader={"timeRemaining": 3})
    run(contest, replay=has_not, board=unreadable, status="COMPLETED", final_board=final_board)

    [(_, ended)] = sender.edits
    assert ended.startswith("🏁 Contest ended")
    assert LINK in ended


def test_the_link_is_left_out_rather_than_splitting_the_message():
    posted: list[str] = []

    def post(url, *, json, headers, timeout):
        posted.append(json["content"])
        return SimpleNamespace(status_code=200, text="", json=lambda: {"id": "1"})

    discord = DiscordRest("token", 1, post=post)

    def message(name_length):
        cashed = (CashedVip("v" * name_length, 1, None, None, 100),)
        summary = SoftFinishSummary("200.00", "100.00", cashed=cashed)
        return build_soft_finish_announcement(
            summary,
            sport_name="NBA",
            contest_name="Main",
            dk_id=42,
            has_replay=True,
            dashboard_base_url=DASHBOARD,
        )

    spare = CHUNK_LIMIT - len(message(1))
    longest_linked, too_long = message(1 + spare), message(2 + spare)

    assert LINK in longest_linked
    assert len(longest_linked) == CHUNK_LIMIT
    assert "Replay" not in too_long
    for text in (longest_linked, too_long):
        assert discord.post_message(text) == "1"  # one piece, so it can be edited and replaced
    assert posted == [longest_linked, too_long]
