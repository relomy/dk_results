"""Lost or damaged state, failed reads and uploads, interrupted and overlapping runs, and clean-up."""

from __future__ import annotations

import datetime

import pytest

from dk_results.contest_replay import LIVE_MAX_FAILURES
from dk_results.contest_replay.live_state import StateDir, run_lock
from dk_results.feed.object_store import ObjectStoreError
from tests.contest_replay.live_builders import LIVE, Feed, payload
from tests.contest_replay.replay_builders import START


def _catch_up(feed: Feed) -> list[int]:
    """Run until nothing is left to backfill; the snapshots each run read."""
    reads = []
    for _ in range(20):
        report = feed.run()
        reads.append(report.read)
        if not report.backfilling:
            return reads
    raise AssertionError("never caught up")


def _fed(tmp_path, count=6) -> Feed:
    feed = Feed(tmp_path)
    feed.feed(count)
    return feed


def test_a_lost_state_file_is_rebuilt_at_24_snapshots_a_run_and_published_only_then(tmp_path) -> None:
    feed = _fed(tmp_path, 60)
    (feed.directory / "100.jsonl").unlink()
    feed.add(60)
    feed.store.uploaded.clear()

    reads = _catch_up(feed)

    assert (reads, feed.store.uploaded) == ([24, 24, 14], [LIVE])
    assert feed.live() == feed.from_scratch()


@pytest.mark.parametrize("damage", ["torn", "middle", "gone", "index", "both"])
def test_damaged_or_lost_state_ends_with_the_same_file(tmp_path, damage) -> None:
    feed = _fed(tmp_path)
    state, index = feed.directory / "100.jsonl", feed.directory / "index.json"
    lines = state.read_bytes().splitlines(keepends=True)
    if damage == "torn":
        state.write_bytes(b"".join(lines)[:-20])
    elif damage == "middle":
        state.write_bytes(b"".join([*lines[:2], b"{nonsense}\n", *lines[3:]]))
    elif damage == "gone":
        state.unlink()
    elif damage == "index":
        index.write_text("{")
    else:
        state.unlink()
        index.unlink()
    feed.add(6)

    _catch_up(feed)

    assert feed.live() == feed.from_scratch()
    assert len(state.read_bytes().splitlines()) == 7


def test_a_failed_snapshot_read_is_not_recorded_and_is_tried_again(tmp_path) -> None:
    feed = _fed(tmp_path)
    missed = feed.add(6)
    feed.add(7)
    feed.store.broken = {missed}

    failed = feed.run()
    feed.store.broken = set()
    feed.run()

    assert failed.failed == [missed]
    assert feed.live() == feed.from_scratch()


def test_a_failed_read_while_backfilling_is_tried_again(tmp_path) -> None:
    feed = _fed(tmp_path)
    (feed.directory / "100.jsonl").unlink()
    feed.add(6)
    feed.store.broken = {feed.snapshots[2]}
    feed.store.uploaded.clear()

    failed = feed.run()
    feed.store.broken = set()
    feed.run()

    assert (failed.failed, failed.published, failed.backfilling) == ([feed.snapshots[2]], [], ["100"])
    assert feed.live() == feed.from_scratch()


def test_a_snapshot_that_never_reads_is_passed_over_and_does_not_stop_the_job(tmp_path) -> None:
    feed = _fed(tmp_path)
    bad = feed.add(6)
    feed.add(7)
    feed.store.broken = {bad}

    for _ in range(LIVE_MAX_FAILURES):
        feed.run()
    feed.run()

    assert len(feed.live()["steps"]) == 7


def test_a_contest_with_bad_data_does_not_hold_up_the_others(tmp_path) -> None:
    """Contest 200's snapshot has no name, so its history cannot take it."""
    feed = Feed(tmp_path)
    for i in range(3):
        feed.add(i, sports={"nflshowdown": payload(i), "nba": payload(i, contest_id="200")})
        feed.run()
    broken = payload(3, contest_id="200")
    del broken["contests"][0]["name"]
    feed.add(3, sports={"nba": broken, "nflshowdown": payload(3)})

    report = feed.run()
    for i in range(4, 6):
        feed.add(i, sports={"nflshowdown": payload(i), "nba": payload(i, contest_id="200")})
        feed.run()

    assert (report.failed[0], report.published) == ("200", ["100"])
    assert len(feed.live()["steps"]) == 6
    assert len(feed.live("200")["steps"]) == 5  # All but the bad one, passed over in the end.


def test_a_failed_upload_is_sent_again(tmp_path) -> None:
    feed = _fed(tmp_path)
    feed.add(6)
    feed.store.broken = {LIVE}

    failed = feed.run()
    feed.store.broken = set()
    again = feed.run()

    assert (failed.failed, failed.published) == (["100"], [])
    assert (again.published, feed.live()) == (["100"], feed.from_scratch())


@pytest.mark.parametrize("fails", ["save_index", "append"])
def test_a_crash_between_appending_and_recording_neither_repeats_nor_loses_a_step(tmp_path, monkeypatch, fails) -> None:
    feed = _fed(tmp_path)
    feed.add(6, sports={"nflshowdown": payload(6), "nba": payload(6, contest_id="200")})
    original = getattr(StateDir, fails)

    def crash(self, *args):
        if fails == "append" and args[0] == "100":
            return original(self, *args)
        raise KeyboardInterrupt

    monkeypatch.setattr(StateDir, fails, crash)
    with pytest.raises(KeyboardInterrupt):
        feed.run()
    monkeypatch.undo()
    feed.feed(1, first=7)

    assert feed.live() == feed.from_scratch()
    assert len((feed.directory / "100.jsonl").read_bytes().splitlines()) == 8


def test_a_crash_after_the_upload_only_uploads_again(tmp_path) -> None:
    feed = _fed(tmp_path)
    feed.add(6)
    feed.store.crash_after_upload = True
    with pytest.raises(KeyboardInterrupt):
        feed.run()
    feed.store.crash_after_upload = False
    sent = feed.live()
    again = feed.run()

    assert (again.published, feed.live()) == (["100"], sent)


def test_a_crash_after_appending_the_final_snapshot_still_ends_the_file(tmp_path, monkeypatch) -> None:
    feed = _fed(tmp_path)
    feed.add(6, payload(6, state="completed"))

    def crash(self, index):
        raise KeyboardInterrupt

    monkeypatch.setattr(StateDir, "save_index", crash)
    with pytest.raises(KeyboardInterrupt):
        feed.run()
    monkeypatch.undo()
    feed.run()

    assert (feed.live()["ends_final"], feed.live()) == (True, feed.from_scratch())


def test_a_manifest_failure_after_appending_the_final_snapshot_still_ends_the_file(tmp_path) -> None:
    """Contest 200, new and started yesterday, needs yesterday's manifest, which fails to read."""
    feed = _fed(tmp_path)
    yesterday = START - datetime.timedelta(days=1)
    feed.add(
        6,
        sports={
            "nflshowdown": payload(6, state="completed"),
            "nba": payload(6, contest_id="200", start=yesterday),
        },
    )
    feed.store.broken = {"manifest/2026-12-12.json"}
    with pytest.raises(ObjectStoreError):
        feed.run()
    feed.store.broken = set()
    feed.run()

    assert (feed.live()["ends_final"], len(feed.live()["steps"])) == (True, 7)


def test_an_unread_snapshot_keeps_the_file_from_turning_final(tmp_path) -> None:
    """A completed snapshot without a cash line is held, the window is over and the full one cannot be read."""
    feed = _fed(tmp_path, 3)
    held = payload(3, state="completed")
    del held["contests"][0]["live_metrics"]
    feed.add(3, held)
    feed.run()
    full = feed.add(4, payload(4, state="completed"))
    feed.store.broken = {full}
    feed.store.uploaded.clear()

    feed.run(now=START + datetime.timedelta(hours=23))

    assert feed.store.uploaded == []


def _both(i: int) -> dict:
    return {"nflshowdown": payload(i), "nba": payload(i, contest_id="200")}


def test_a_bad_snapshot_is_given_up_after_three_runs_for_every_contest_at_once(tmp_path, caplog) -> None:
    feed = Feed(tmp_path)
    for i in range(6):
        feed.add(i, sports=_both(i))
        feed.run()
    for contest_id in ("100", "200"):
        (feed.directory / f"{contest_id}.jsonl").unlink()
    feed.add(6, sports=_both(6))
    bad = feed.snapshots[2]
    feed.store.broken = {bad}

    reports = [feed.run() for _ in range(3)]

    assert [report.backfilling for report in reports] == [["100", "200"], ["100", "200"], []]
    assert [report.failed for report in reports] == [[bad]] * 3
    assert f"live_replay could not read {bad}" in caplog.messages
    assert [(r.levelname, r.message) for r in caplog.records if "passing over" in r.message] == [
        ("WARNING", f"live_replay passing over {bad} after 3 runs")
    ]


def test_a_contest_cancelled_while_backfilling_is_not_backfilled_any_more(tmp_path) -> None:
    feed = _fed(tmp_path, 60)
    (feed.directory / "100.jsonl").unlink()
    feed.add(60)
    feed.run()
    feed.add(61, payload(61, state="cancelled"))

    report = feed.run()

    assert report.backfilling == []


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("100.jsonl", "{nonsense}\n", "live_replay contest_id=100 damaged state, dropping from there"),
        ("index.json", "{", "live_replay damaged index, starting a new one"),
    ],
)
def test_damaged_state_is_warned_about(tmp_path, caplog, name, text, message) -> None:
    feed = _fed(tmp_path)
    (feed.directory / name).write_text(text)
    feed.add(6)

    feed.run()

    assert ("WARNING", message) in [(r.levelname, r.message) for r in caplog.records]


def test_a_history_with_nothing_readable_is_deleted_named_and_counted_as_failed(tmp_path, caplog) -> None:
    feed = _fed(tmp_path)
    (feed.directory / "300.jsonl").write_text("{nonsense}\n")

    report = feed.run()

    assert report.failed == ["300"]
    assert not (feed.directory / "300.jsonl").exists()
    assert ("WARNING", "live_replay contest_id=300 nothing readable in its history, deleting it") in [
        (r.levelname, r.message) for r in caplog.records
    ]


def test_a_contest_id_that_is_not_a_number_is_skipped_and_shown_quoted(tmp_path, caplog) -> None:
    feed = Feed(tmp_path)
    feed.add(0, payload(0, contest_id="../7"))

    feed.run()

    assert list(feed.directory.glob("*.jsonl")) == []
    assert ("WARNING", "live_replay skipping a contest whose id is not a number: '../7'") in [
        (r.levelname, r.message) for r in caplog.records
    ]


def test_a_run_while_another_holds_the_lock_does_nothing(tmp_path) -> None:
    feed = _fed(tmp_path)
    feed.add(6)
    feed.store.reads.clear()

    with run_lock(feed.directory) as held:
        report = feed.run()

    assert (held, report.locked, feed.store.reads) == (True, True, [])


def test_a_new_contest_the_feed_picked_up_late_is_built_from_its_start(tmp_path) -> None:
    """No run has seen the first 8 snapshots, so the state starts as if lost."""
    feed = Feed(tmp_path)
    for i in range(9):
        feed.add(i)

    _catch_up(feed)

    assert feed.live() == feed.from_scratch()


def test_the_state_goes_once_the_finished_replay_exists(tmp_path) -> None:
    feed = _fed(tmp_path)
    feed.add(6, payload(6, state="completed"))
    feed.run()
    feed.store.objects["results/replay/100.json"] = {}
    feed.store.uploaded.clear()

    feed.run(now=feed.now + datetime.timedelta(hours=2))
    feed.add(7, payload(7, state="completed"))
    feed.run(now=feed.now + datetime.timedelta(hours=2))

    assert not (feed.directory / "100.jsonl").exists()
    assert feed.store.uploaded == []


def test_a_contest_first_seen_completed_with_a_finished_replay_is_not_followed(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.store.objects["results/replay/100.json"] = {}
    feed.add(5, payload(5, state="completed"))

    report = feed.run()

    assert (report.read, report.backfilling, feed.store.uploaded) == (1, [], [])


def test_state_is_dropped_14_days_after_the_contest_was_last_seen(tmp_path) -> None:
    feed = _fed(tmp_path)

    feed.run(now=START + datetime.timedelta(days=13))
    kept = (feed.directory / "100.jsonl").exists()
    feed.run(now=START + datetime.timedelta(days=15))

    assert (kept, (feed.directory / "100.jsonl").exists()) == (True, False)
    assert "100" not in StateDir(feed.directory).load_index().contests
