"""What the live replay job publishes while a contest runs, and what a normal run touches."""

from __future__ import annotations

import copy
import datetime

from dk_results.cli.live_replay import main
from dk_results.contest_replay import Replay
from tests.contest_replay.live_builders import LIVE, SHOWN, Feed, payload
from tests.contest_replay.replay_builders import FIVE, START, iso, run, slots, vip


def test_step_by_step_gives_the_same_file_as_building_from_scratch(tmp_path) -> None:
    feed = Feed(tmp_path)

    feed.feed(30)

    document = feed.live()
    assert document == feed.from_scratch()
    assert (document["live"], document["ends_final"], len(document["steps"])) == (True, False, 30)
    assert set(feed.store.uploaded) == {LIVE}
    Replay.model_validate(document)


def test_the_first_file_is_published_at_the_second_step(tmp_path) -> None:
    feed = Feed(tmp_path)

    feed.feed(1)
    first = list(feed.store.uploaded)
    feed.feed(1, first=1)

    assert (first, feed.store.uploaded, len(feed.live()["steps"])) == ([], [LIVE], 2)


def test_a_normal_run_reads_only_the_manifest_and_the_new_snapshot(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(10)
    key = feed.add(10)
    feed.store.reads.clear()

    report = feed.run()

    assert feed.store.reads == ["manifest/2026-12-13.json", key]
    assert (report.read, report.published, report.failed) == (1, ["100"], [])


def test_a_run_with_nothing_new_reads_the_manifest_alone_and_uploads_nothing(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(5)
    feed.store.reads.clear()
    feed.store.uploaded.clear()

    feed.run(now=feed.now + datetime.timedelta(minutes=30))

    assert (feed.store.reads, feed.store.uploaded) == (["manifest/2026-12-13.json"], [])


def test_a_missed_run_is_made_up_from_the_snapshots_it_skipped(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(5)
    for i in range(5, 12):
        feed.add(i)

    feed.run()

    assert feed.live() == feed.from_scratch()


def test_a_long_outage_is_published_only_once_caught_up(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    for i in range(3, 33):
        feed.add(i)

    behind = feed.run()
    caught_up = feed.run()

    assert (behind.read, behind.published, caught_up.published) == (24, [], ["100"])
    assert feed.live() == feed.from_scratch()


def test_a_new_utc_day_is_followed(tmp_path) -> None:
    feed = Feed(tmp_path, datetime.datetime(2026, 12, 13, 23, 45, tzinfo=datetime.UTC))
    feed.feed(3)
    feed.add(3)
    feed.store.reads.clear()

    feed.run()
    feed.feed(3, first=4)

    assert feed.store.reads[:2] == ["manifest/2026-12-13.json", "manifest/2026-12-14.json"]
    assert feed.live() == feed.from_scratch()
    feed.add(7)
    feed.store.reads.clear()
    feed.run()
    assert [key for key in feed.store.reads if key.startswith("manifest/")] == ["manifest/2026-12-14.json"]


def test_more_than_200_steps_are_thinned_and_the_vip_keeps_its_key(tmp_path) -> None:
    feed = Feed(tmp_path)
    for i in range(220):
        feed.add(i)
    feed.run()  # The first run starts at the newest snapshot, so the other 219 are backfilled.
    while feed.run().backfilling:
        pass

    document = feed.live()
    assert len(document["steps"]) == 200
    assert document == feed.from_scratch()
    assert [entry["entry_key"] for entry in document["vips"]] == ["a"]


def test_two_contests_in_one_snapshot_each_get_their_own_file(tmp_path) -> None:
    feed = Feed(tmp_path)
    for i in range(4):
        feed.add(i, sports={"nflshowdown": payload(i), "nba": payload(i, contest_id="200", cash=10.0)})
        feed.run()

    assert [len(feed.live(c)["steps"]) for c in ("100", "200")] == [4, 4]
    assert (feed.live("200")["sport"], feed.live("200")) == ("nba", feed.from_scratch("200"))


def test_a_contest_that_leaves_the_feed_and_comes_back_keeps_its_history_with_a_gap(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(4)
    for i in range(4, 10):
        feed.add(i, payload(i, contest_id="200"))
        feed.run()
    away = feed.live()
    feed.feed(3, first=10)

    assert (len(away["steps"]), away["ends_final"]) == (4, False)
    assert feed.live() == feed.from_scratch()
    assert [step["gap_before"] for step in feed.live()["steps"]] == [False] * 4 + [True, False, False]
    assert feed.live("200") == feed.from_scratch("200")


def test_a_cancelled_contest_is_no_longer_updated(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    before = feed.live()
    feed.store.uploaded.clear()

    feed.add(3, payload(3, state="cancelled"))
    feed.run()
    feed.feed(2, first=4)

    assert (feed.store.uploaded, feed.live()) == ([], before)


def test_a_completed_snapshot_without_points_then_a_full_one_gives_one_final_step(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    feed.add(3, payload(3, state="completed", cash=0.0) | {"contests": [_without_cash(payload(3, state="completed"))]})
    feed.run()
    held = feed.live()
    feed.add(4, payload(4, state="completed"))
    feed.run()
    feed.add(5, payload(5, state="completed"))
    feed.run()
    feed.run(now=START + datetime.timedelta(days=1))

    assert (held["ends_final"], len(held["steps"])) == (False, 3)
    assert (feed.live()["ends_final"], [s["at"] for s in feed.live()["steps"]][-2:]) == (
        True,
        [iso(START + 2 * FIVE), iso(START + 4 * FIVE)],
    )


def test_without_a_full_final_snapshot_the_file_turns_final_only_after_the_completion_window(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    feed.add(3, payload(3) | {"contests": [_without_cash(payload(3, state="completed"))]})
    feed.run()
    completed_at = START + datetime.timedelta(hours=4)
    feed.store.uploaded.clear()

    feed.run(now=completed_at + datetime.timedelta(hours=17, minutes=59))
    early = list(feed.store.uploaded)
    feed.run(now=completed_at + datetime.timedelta(hours=18))
    feed.run(now=completed_at + datetime.timedelta(hours=19))

    assert (early, feed.store.uploaded) == ([], [LIVE])
    assert (feed.live()["ends_final"], len(feed.live()["steps"])) == (True, 4)


def _without_cash(sport_payload) -> dict:
    contest = dict(sport_payload["contests"][0])
    del contest["live_metrics"]
    return contest


def test_a_dry_run_publishes_nothing_and_changes_no_state(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    feed.add(3)
    before = {path.name: path.read_bytes() for path in feed.directory.iterdir()}
    feed.store.uploaded.clear()

    report = feed.run(dry_run=True)

    assert (report.published, feed.store.uploaded) == (["100"], [])
    assert {path.name: path.read_bytes() for path in feed.directory.iterdir()} == before


def test_the_command_reports_and_leaves_the_other_outputs_alone(tmp_path, caplog) -> None:
    feed = Feed(tmp_path)
    feed.feed(2)
    feed.add(2)
    feed.store.objects["results/recent.json"] = {"contests": []}

    with caplog.at_level("INFO"):
        code = main([], store=feed.store, directory=feed.directory, now=feed.now)

    assert code == 0
    assert "live_replay done dry_run=False read=1 published=1 published_ids=100 backfilling=- failed=0" in caplog.text
    assert set(feed.store.uploaded) == {LIVE}
    assert feed.store.objects["results/recent.json"] == {"contests": []}


def test_the_command_fails_when_a_manifest_cannot_be_read(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.add(0)
    feed.store.broken = {"manifest/2026-12-13.json"}

    assert main([], store=feed.store, directory=feed.directory, now=feed.now) == 1


def test_snapshots_from_before_the_start_are_no_steps(tmp_path) -> None:
    """The contest is first seen 3 hours before its start: step by step, rebuilt and finished all begin there."""
    kickoff = START + 36 * FIVE
    live = Feed(tmp_path / "stepped")
    for i in range(40):
        live.add(i, payload(i, start=kickoff, state="completed" if i == 39 else "live"))
        live.run()
        if i < 37:
            assert live.store.uploaded == []
    rebuilt = Feed(tmp_path / "rebuilt")
    rebuilt.store, rebuilt.now = copy.deepcopy(live.store), live.now
    rebuilt.store.objects.pop(LIVE)
    while rebuilt.run().backfilling:
        pass
    run(live.store, min_steps=1)

    first_steps = [
        document["steps"][0]["at"]
        for document in (live.live(), rebuilt.live(), live.store.objects["results/replay/100.json"])
    ]
    assert first_steps == [iso(kickoff)] * 3
    assert len((live.directory / "100.jsonl").read_bytes().splitlines()) == 40


def test_a_start_moved_later_drops_the_steps_before_it(tmp_path) -> None:
    """The feed covered the contest, then its start moved half an hour on."""
    feed = Feed(tmp_path)
    feed.feed(3)
    for i in range(3, 9):
        feed.add(i, payload(i, start=START + 6 * FIVE))
        feed.run()

    assert [step["at"] for step in feed.live()["steps"]] == [iso(START + i * FIVE) for i in (6, 7, 8)]
    assert feed.live()["steps"][0]["gap_before"] is False


def test_a_start_moved_later_and_back_gives_the_same_steps_live_rebuilt_and_finished(tmp_path) -> None:
    """One snapshot says the start is an hour on; the newest start is the one that counts."""
    feed = Feed(tmp_path)
    for i in range(9):
        start = START + 12 * FIVE if i == 4 else START
        feed.add(i, payload(i, start=start, state="completed" if i == 8 else "live"))
        feed.run()
    stepped = feed.live()
    (feed.directory / "100.jsonl").unlink()
    while feed.run().backfilling:
        pass
    run(feed.store, min_steps=1)

    expected = [iso(START + i * FIVE) for i in range(9)]
    for document in (stepped, feed.live(), feed.store.objects["results/replay/100.json"]):
        assert [step["at"] for step in document["steps"]] == expected


def test_a_vip_seen_only_before_a_later_start_is_left_out(tmp_path) -> None:
    feed = Feed(tmp_path)
    for i in range(9):
        body = payload(i, start=START if i < 3 else START + 6 * FIVE)
        if i < 3:
            body["contests"][0]["vip_lineups"].append(vip("b", 30.0, slots(*SHOWN), 2))
        feed.add(i, body)
        feed.run()

    assert [entry["entry_key"] for entry in feed.live()["vips"]] == ["a"]


def test_entry_count_is_the_contests_maximum_and_survives_a_rebuild(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.add(0, payload(0, max_entries=500))
    feed.run()
    feed.add(1, payload(1, max_entries=600))
    feed.run()
    stepped = feed.live()["entry_count"]
    (feed.directory / "100.jsonl").unlink()
    feed.add(2, payload(2, max_entries=600))
    feed.run()
    rebuilt = feed.live()["entry_count"]
    feed.add(3)
    feed.run()

    assert (stepped, rebuilt, feed.live()["entry_count"]) == (600, 600, None)
