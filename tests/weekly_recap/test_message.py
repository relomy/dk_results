"""The post's exact words, its fixed rotation and its length."""

import datetime

import pytest

from dk_results.weekly_recap import RecapWeek, plain_text, render

WEEK = RecapWeek(datetime.date(2027, 1, 11))


def _showdown(contest, others):
    entries = [("ana_test", 99, "CPT Alpha FLEX Beta"), *others(1, 90), *others(2, 10)]
    return contest(entries, paid=2, sport="NFLShowdown", name="NFL Showdown Double Up (MIN vs SF)")


def test_the_post_is_a_top_line_and_a_box_of_awards(contest, others, recap_of):
    top, box = render(recap_of([_showdown(contest, others)]), WEEK)

    assert top == {
        "type": 10,
        "content": "📋 **Jan 5 \u2013 Jan 11:** The crew cashed **1 of 1**. It got back more than the entry.",
    }
    assert (box["type"], box["accent_color"]) == (17, 0x5865F2)
    assert [block["content"] for block in box["components"]] == [
        "## 🏆 Week awards · Jan 5 \u2013 Jan 11",
        (
            "**💎 Best lineup**\nIn MIN vs SF (Tue), ana\\_test finished **1st of 4** with a lineup nobody else had."
            " Alpha at captain."
        ),
        "-# Only contests with saved standings are counted.",
    ]


@pytest.mark.parametrize(
    ("ending", "sentence"),
    [
        ("2027-01-18", "ana\\_test, MIN vs SF (Tue): **1st of 4**. Alpha at captain. Nobody outside the crew had it."),
        (
            "2027-01-25",
            "An original from ana\\_test: **1st of 4** in MIN vs SF (Tue). Alpha at captain. No one else played it.",
        ),
    ],
)
def test_sentences_rotate_by_week_number_and_repeat_for_the_same_week(contest, others, ending, sentence, recap_of):
    week = RecapWeek(datetime.date.fromisoformat(ending))
    recap = recap_of([_showdown(contest, others)])

    assert render(recap, week)[1]["components"][1]["content"] == f"**💎 Best lineup**\n{sentence}"
    assert render(recap, week) == render(recap, week)


def test_a_friend_with_two_entries_is_named_once_and_counted_twice(contest, others, recap_of):
    entries = [("ana_test (1/2)", 99, "PG A"), ("ana_test (2/2)", 99, "PG A"), *others(3, 10)]

    text = plain_text(render(recap_of([contest(entries, paid=2, group={"ana_test": "Ana"})]), WEEK))

    assert "cashed **2 of 2**" in text
    assert text.count("Ana") == 1


def test_lone_wolf_says_who_made_the_difference(contest, others, recap_of):
    players = [("Shared", "PG", 10.0), ("Loner Pick", "PG", 31.5), ("Crowd Pick", "PG", 2.0)]
    entries = [
        ("ana_test", 99, "PG Shared PG Loner Pick"),
        ("bo_test", 10, "PG Shared PG Crowd Pick"),
        ("cy_test", 10, "PG Shared PG Crowd Pick"),
        *others(2, 50),
    ]
    # di_test's contests take the earlier awards, so both results are still free for Lone wolf.
    decoys = [
        contest([("di_test", 100, "PG Best"), *others(199, 10)], paid=100, dk_id=2),
        contest([("di_test", 60.01, "PG Sweat"), *others(1, 70), *others(1, 60)], paid=2, dk_id=3),
        contest([("di_test", 59.99, "PG Miss"), *others(2, 60)], paid=2, dk_id=4),
    ]

    box = render(recap_of([contest(entries, paid=1, players=players), *decoys]), WEEK)[1]

    assert box["components"][-2]["content"] == (
        "**🐺 Lone wolf**\nNBA (Tue): ana\\_test broke ranks. Got back double; bo\\_test and cy\\_test got back"
        " nothing. The difference: Loner Pick (31.5 pts)."
    )


def test_long_names_and_a_big_group_stay_within_discords_limit(contest, others, recap_of):
    group = {f"user{n:02}_test": "W" * 39 + chr(65 + n % 26) for n in range(40)}
    lone = [("user00_test", 99, "PG Lone")]
    shared = [(name, 10, "PG Shared") for name in list(group)[1:]]

    components = render(recap_of([contest([*lone, *shared, *others(20, 50)], paid=15, group=group)]), WEEK)

    text = plain_text(components)
    assert "39 of the crew" in text
    assert len(text) < 4000


@pytest.mark.parametrize(
    ("tied", "said"),
    [(8, "25% of the entry"), (28, "7% of the entry"), (300, "under 1% of the entry")],
)
def test_a_return_below_the_entry_is_a_percentage(contest, others, recap_of, tied, said):
    # One paid place split ``tied`` ways.
    entries = [("ana_test", 50, "PG A"), *others(tied - 1, 50)]

    text = plain_text(render(recap_of([contest(entries, paid=1)]), WEEK))

    assert f"**🫠 “Cashed”**\nana\\_test “cashed” NBA (Tue): {said} came home." in text
