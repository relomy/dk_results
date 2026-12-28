"""``results/replays.json``: what each replay job puts in it, what stays, and how a failed update is repaired."""

from __future__ import annotations

import datetime
import json
import threading
from pathlib import Path

import pytest

from dk_results.cli.contest_replay import main as contest_replay_main
from dk_results.cli.live_replay import main as live_replay_main
from dk_results.contest_replay import (
    LIST_KEY,
    LOCK_NAME,
    PENDING_NAME,
    ContestRecord,
    ReplayList,
    rebuild_list,
    update_list,
)
from tests.contest_replay.live_builders import LIVE, Feed, payload
from tests.contest_replay.replay_builders import FIVE, NOW, START, MemoryStore, run, slots, sport, vip

FINISHED = "results/replay/100.json"
# The synthetic contests complete four hours after they start.
ENDED = START + datetime.timedelta(hours=4)


def _listed(store: MemoryStore) -> dict[str, dict]:
    document = store.objects[LIST_KEY]
    ReplayList.model_validate(document)
    return {item["contest_id"]: item for item in document["replays"]}


def _payload(contest_id: str, state: str, start: datetime.datetime):
    lineup = slots(("CPT", "qb"), ("FLEX", "rb"))
    return sport(contest_id=contest_id, cash=50.0, vips=[vip("a", 57.5, lineup, 3)], state=state, start=start)


def _finished(store: MemoryStore, contest_id: str = "100", at: datetime.datetime = START) -> None:
    """Three snapshots of a contest that completes, for the finished job."""
    for i in range(3):
        state = "completed" if i == 2 else "live"
        store.add_snapshot(at + i * FIVE, {"nflshowdown": _payload(contest_id, state, at)})


def _over(feed: Feed) -> None:
    """A contest the live job follows to its end."""
    feed.feed(3)
    feed.add(3, payload(3, state="completed"))


def test_the_finished_job_lists_each_vips_margin_and_rank(tmp_path) -> None:
    store = MemoryStore()
    _finished(store)

    run(store, list_lock=tmp_path / LOCK_NAME)

    item = _listed(store)["100"]
    assert item["vips"] == [{"entry_key": "a", "name": "vip_a", "margin": 7.5, "rank": 3}]
    assert (item["sport"], item["ends_final"], "live" in item) == ("nflshowdown", True, False)
    assert (item["completed_at"], item["expires_at"]) == ("2026-12-13T22:00:00Z", "2027-12-12T22:00:00Z")


@pytest.mark.parametrize("cash", [None, 0.0])
def test_a_margin_without_a_cash_line_is_unknown(tmp_path, cash) -> None:
    store = MemoryStore()
    for i in range(3):
        lineup = slots(("CPT", "qb"), ("FLEX", "rb"))
        store.add_snapshot(START + i * FIVE, {"nflshowdown": sport(cash=cash, vips=[vip("a", 57, lineup)])})

    run(store, list_lock=tmp_path / LOCK_NAME, completed={"100": "2026-12-13T22:00:00Z"})

    assert _listed(store)["100"]["vips"][0]["margin"] is None


def test_a_contest_without_vips_is_listed_with_none(tmp_path) -> None:
    store = MemoryStore()
    for i in range(3):
        store.add_snapshot(START + i * FIVE, {"nflshowdown": sport(state="completed" if i == 2 else "live")})

    run(store, list_lock=tmp_path / LOCK_NAME)

    assert _listed(store)["100"]["vips"] == []


def test_the_live_job_lists_a_contest_once_it_is_over_and_not_before(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    while_running = (feed.store.list_uploads, LIST_KEY in feed.store.reads)
    feed.add(3, payload(3, state="completed"))

    report = feed.run()

    assert while_running == (0, False)
    assert (report.list_failed, _listed(feed.store)["100"]["live"]) == (False, True)
    assert _listed(feed.store)["100"]["expires_at"] == "2027-01-11T22:00:00Z"


def test_the_two_jobs_keep_each_others_items(tmp_path) -> None:
    feed = Feed(tmp_path)
    _over(feed)
    feed.run()
    other = START - datetime.timedelta(days=1)
    _finished(feed.store, "200", other)

    run(feed.store, list_lock=tmp_path / LOCK_NAME)

    assert set(_listed(feed.store)) == {"100", "200"}
    assert "live" not in _listed(feed.store)["200"]


def test_a_second_writer_waits_for_the_first(tmp_path) -> None:
    lock = tmp_path / LOCK_NAME
    store = MemoryStore()
    store.objects[LIST_KEY] = {"schema_version": 1, "replays": []}
    first, second = (_item(contest_id) for contest_id in ("1", "2"))
    other = threading.Thread(target=update_list, args=(store, lock, NOW, [second]))
    waited: list[bool] = []
    upload = store.put_compact_json

    def upload_while_the_other_tries(key, body):
        if not waited:
            waited.append(True)
            other.start()
            other.join(0.2)
            waited.append(other.is_alive())
        upload(key, body)

    store.put_compact_json = upload_while_the_other_tries

    update_list(store, lock, NOW, [first])
    other.join(5)

    assert waited == [True, True]
    assert set(_listed(store)) == {"1", "2"}


def _item(contest_id: str, *, live: bool = False, days: int = 10) -> dict:
    item = {
        "contest_id": contest_id,
        "sport": "nfl",
        "contest_name": "Synthetic Contest",
        "start_time": "2026-12-13T18:00:00Z",
        "completed_at": "2026-12-13T22:00:00Z",
        "ends_final": True,
        "paid_places": 10,
        "entry_count": 100,
        "expires_at": (NOW + datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "vips": [],
    }
    return {**item, "live": True} if live else item


def test_a_later_live_run_does_not_replace_the_finished_item(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.feed(3)
    elsewhere = MemoryStore()
    _finished(elsewhere)
    run(elsewhere, list_lock=tmp_path / LOCK_NAME)
    feed.store.objects.update({key: elsewhere.objects[key] for key in (FINISHED, LIST_KEY)})
    finished = _listed(feed.store)["100"]
    # As after a lost index: the live job has not yet seen the finished file, so it publishes and lists.
    feed.add(3, payload(3, state="completed"))

    report = feed.run()

    assert report.published == ["100"]
    assert _listed(feed.store)["100"] == finished


def test_the_finished_item_replaces_the_live_one(tmp_path) -> None:
    store = MemoryStore()
    update_list(store, tmp_path / LOCK_NAME, NOW, [_item("1", live=True)])

    update_list(store, tmp_path / LOCK_NAME, NOW, [_item("1")])

    assert "live" not in _listed(store)["1"]


def test_newest_comes_first(tmp_path) -> None:
    store = MemoryStore()
    older = {**_item("2"), "completed_at": None, "start_time": "2026-12-01T18:00:00Z"}

    update_list(store, tmp_path / LOCK_NAME, NOW, [older, _item("1")])

    assert list(_listed(store)) == ["1", "2"]


@pytest.mark.parametrize("fault", ["broken", "unwritable"])
def test_a_failed_update_in_the_live_job_is_repaired_by_a_later_run(tmp_path, fault) -> None:
    feed = Feed(tmp_path)
    feed.store.objects[LIST_KEY] = {"schema_version": 1, "replays": []}
    _over(feed)
    getattr(feed.store, fault).add(LIST_KEY)

    failed = feed.run()
    getattr(feed.store, fault).clear()
    later = feed.run(now=feed.now + FIVE)

    assert (failed.list_failed, failed.published, later.list_failed, later.published) == (True, ["100"], False, [])
    assert LIVE in feed.store.objects
    assert set(_listed(feed.store)) == {"100"}


def test_the_live_command_exits_1_when_the_list_fails(tmp_path) -> None:
    feed = Feed(tmp_path)
    _over(feed)
    feed.store.unwritable.add(LIST_KEY)

    code = live_replay_main([], store=feed.store, directory=feed.directory, now=feed.now)

    assert (code, LIVE in feed.store.objects) == (1, True)


@pytest.mark.parametrize("fault", ["broken", "unwritable"])
def test_a_failed_update_in_the_finished_job_is_repaired_by_a_later_run(tmp_path, fault) -> None:
    store = MemoryStore()
    store.objects[LIST_KEY] = {"schema_version": 1, "replays": []}
    _finished(store)
    getattr(store, fault).add(LIST_KEY)

    failed = run(store, list_lock=tmp_path / LOCK_NAME)
    getattr(store, fault).clear()
    later = run(store, list_lock=tmp_path / LOCK_NAME)

    assert (failed.list_failed, store.uploaded, later.already_published) == (True, [FINISHED], 1)
    assert (later.list_failed, set(_listed(store))) == (False, {"100"})


def test_the_finished_command_exits_1_when_the_list_fails(tmp_path) -> None:
    store = MemoryStore()
    _finished(store)
    store.unwritable.add(LIST_KEY)

    code = contest_replay_main([], store=store, record_of=_no_record, now=NOW, directory=tmp_path)

    assert code == 1


def _no_record(_contest_id: str) -> ContestRecord:
    return ContestRecord()


def test_a_finished_run_with_nothing_new_writes_nothing(tmp_path) -> None:
    store = MemoryStore()
    _finished(store)
    run(store, list_lock=tmp_path / LOCK_NAME)
    before = store.list_uploads
    store.listings.clear()

    run(store, list_lock=tmp_path / LOCK_NAME)

    assert (before, store.list_uploads, store.listings) == (1, 1, [])


def test_a_live_run_with_nothing_newly_over_neither_reads_nor_writes_the_list(tmp_path) -> None:
    feed = Feed(tmp_path)
    _over(feed)
    feed.run()
    feed.store.reads.clear()

    feed.run(now=feed.now + datetime.timedelta(hours=2))

    assert LIST_KEY not in feed.store.reads
    assert feed.store.list_uploads == 1


@pytest.mark.parametrize("damage", [None, {"schema_version": 1, "replays": [{"contest_id": "9"}]}])
def test_a_missing_or_damaged_list_is_built_again_from_the_files(tmp_path, damage) -> None:
    store = MemoryStore()
    _finished(store)
    run(store, list_lock=tmp_path / LOCK_NAME)
    good = store.objects.pop(LIST_KEY)
    # A contest the finished job can no longer discover, its snapshots gone.
    old = {**store.objects[FINISHED], "contest_id": "50"}
    store.objects["results/replay/50.json"] = old
    if damage is not None:
        store.objects[LIST_KEY] = damage

    run(store, list_lock=tmp_path / LOCK_NAME)

    assert set(_listed(store)) == {"100", "50"}
    assert _listed(store)["100"] == good["replays"][0]


def test_a_list_that_is_not_json_counts_as_damaged(tmp_path) -> None:
    store = MemoryStore()
    read = store.get_json

    def not_json(key):
        if key == LIST_KEY and key not in store.objects:
            raise json.JSONDecodeError("Expecting value", "<html>", 0)
        return read(key)

    store.get_json = not_json

    update_list(store, tmp_path / LOCK_NAME, NOW, [_item("1")])

    assert set(_listed(store)) == {"1"}


@pytest.mark.parametrize("fault", ["results/replay/", FINISHED])
def test_a_list_is_not_built_from_files_that_cannot_all_be_read(tmp_path, fault) -> None:
    store = MemoryStore()
    _finished(store)
    run(store, list_lock=tmp_path / LOCK_NAME)
    del store.objects[LIST_KEY]
    store.broken.add(fault)

    with pytest.raises(RuntimeError):
        update_list(store, tmp_path / LOCK_NAME, NOW, [_item("1")])

    assert LIST_KEY not in store.objects


@pytest.mark.parametrize(("live", "lifetime"), [(False, 364), (True, 29)])
def test_an_item_goes_a_day_before_its_file(tmp_path, live, lifetime) -> None:
    feed = Feed(tmp_path)
    if live:
        _over(feed)
        feed.run()
    else:
        _finished(feed.store)
        run(feed.store, list_lock=tmp_path / LOCK_NAME)
    ends = (ENDED if live else START + datetime.timedelta(hours=4)) + datetime.timedelta(days=lifetime)

    update_list(feed.store, tmp_path / LOCK_NAME, ends - FIVE)
    kept = set(_listed(feed.store))
    update_list(feed.store, tmp_path / LOCK_NAME, ends)

    assert (kept, _listed(feed.store)) == ({"100"}, {})


def test_rebuild_takes_finished_files_over_live_ones_and_only_live_ones_that_are_over(tmp_path) -> None:
    store = MemoryStore()
    _finished(store)
    run(store, list_lock=tmp_path / LOCK_NAME)
    over = {**store.objects[FINISHED], "live": True}
    store.objects["results/live-replay/100.json"] = over
    store.objects["results/live-replay/200.json"] = {**over, "contest_id": "200"}
    store.objects["results/live-replay/300.json"] = {**over, "contest_id": "300", "ends_final": False}
    # A finished file that stops early is listed all the same.
    store.objects["results/replay/400.json"] = {**store.objects[FINISHED], "contest_id": "400", "ends_final": False}
    del store.objects[LIST_KEY]

    listed, stored = rebuild_list(store, tmp_path / LOCK_NAME, NOW)

    assert (listed, stored.bad) == (3, [])
    assert {i: item.get("live", False) for i, item in _listed(store).items()} == {
        "100": False,
        "200": True,
        "400": False,
    }


def test_the_rebuild_command_leaves_out_a_bad_file_and_says_so(tmp_path, caplog) -> None:
    store = MemoryStore()
    _finished(store)
    run(store, list_lock=tmp_path / LOCK_NAME)
    store.objects["results/replay/9.json"] = {"steps": []}
    del store.objects[LIST_KEY]

    with caplog.at_level("INFO"):
        code = contest_replay_main(["--rebuild-list"], store=store, now=NOW, directory=tmp_path)

    assert (code, set(_listed(store))) == (1, {"100"})
    assert "listed=1 bad=1 bad_keys=results/replay/9.json" in caplog.text


def test_dry_runs_write_nothing(tmp_path) -> None:
    feed = Feed(tmp_path)
    _over(feed)
    _finished(feed.store, "200", START - datetime.timedelta(days=1))
    before = dict(feed.store.objects)

    assert live_replay_main(["--dry-run"], store=feed.store, directory=feed.directory, now=feed.now) == 0
    assert contest_replay_main(["--dry-run"], store=feed.store, record_of=_no_record, now=NOW, directory=tmp_path) == 0
    assert contest_replay_main(["--rebuild-list", "--dry-run"], store=feed.store, now=NOW, directory=tmp_path) == 0

    assert feed.store.objects == before
    assert not (tmp_path / LOCK_NAME).exists()


def test_the_lock_is_shared_in_the_state_directory(tmp_path: Path) -> None:
    feed = Feed(tmp_path)
    _over(feed)

    feed.run()

    assert (tmp_path / LOCK_NAME).exists()


def test_an_item_the_finished_job_could_not_list_outlasts_its_search_window(tmp_path) -> None:
    store = MemoryStore()
    store.objects[LIST_KEY] = {"schema_version": 1, "replays": []}
    _finished(store)
    store.unwritable.add(LIST_KEY)
    run(store, list_lock=tmp_path / LOCK_NAME)
    store.unwritable.clear()

    later = run(store, list_lock=tmp_path / LOCK_NAME, now=NOW + datetime.timedelta(days=40))

    assert (later.found, set(_listed(store))) == (0, {"100"})
    assert not (tmp_path / PENDING_NAME).exists()


def test_the_live_job_retries_what_the_finished_job_could_not_list(tmp_path) -> None:
    feed = Feed(tmp_path)
    feed.store.objects[LIST_KEY] = {"schema_version": 1, "replays": []}
    _finished(feed.store, "200", START - datetime.timedelta(days=1))
    feed.store.unwritable.add(LIST_KEY)
    run(feed.store, list_lock=tmp_path / LOCK_NAME)
    feed.store.unwritable.clear()
    feed.add(0)

    feed.run()

    assert set(_listed(feed.store)) == {"200"}


def test_a_damaged_queue_does_not_stop_the_list(tmp_path) -> None:
    (tmp_path / PENDING_NAME).write_text("[1]")
    store = MemoryStore()

    update_list(store, tmp_path / LOCK_NAME, NOW, [_item("1")])

    assert set(_listed(store)) == {"1"}


@pytest.mark.parametrize("change", [{"contest_id": 9}, {"start_time": "soon"}])
def test_a_stored_file_the_list_cannot_hold_is_left_out_and_reported(tmp_path, change) -> None:
    store = MemoryStore()
    _finished(store)
    run(store, list_lock=tmp_path / LOCK_NAME)
    store.objects["results/replay/9.json"] = {**store.objects[FINISHED], **change}
    del store.objects[LIST_KEY]

    report = run(store, list_lock=tmp_path / LOCK_NAME)

    assert (report.list_failed, set(_listed(store))) == (True, {"100"})


def test_without_a_state_directory_the_finished_job_still_publishes(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)
    monkeypatch.setattr("dk_results.cli.contest_replay.load_and_apply_settings", lambda: None)
    store = MemoryStore()
    for i in range(12):
        state = "completed" if i == 11 else "live"
        store.add_snapshot(START + i * FIVE, {"nflshowdown": _payload("100", state, START)})

    code = contest_replay_main([], store=store, record_of=_no_record, now=NOW)

    assert (code, store.uploaded, LIST_KEY in store.objects) == (1, [FINISHED], False)


def test_a_live_file_the_list_cannot_hold_is_published_once(tmp_path, monkeypatch) -> None:
    def unusable(_document):
        raise ValueError("not a list item")

    monkeypatch.setattr("dk_results.contest_replay.live.list_item", unusable)
    feed = Feed(tmp_path)
    _over(feed)

    first = feed.run()
    later = feed.run(now=feed.now + FIVE)

    assert (first.published, first.failed, first.list_failed) == (["100"], [], True)
    assert (later.published, later.failed, later.list_failed) == ([], [], False)
    assert feed.live()["ends_final"] is True


def test_a_live_item_that_cannot_be_queued_is_tried_again(tmp_path) -> None:
    feed = Feed(tmp_path)
    _over(feed)
    # A directory where the queue is written makes saving it fail.
    blocker = tmp_path / f"{PENDING_NAME}.tmp"
    blocker.mkdir()

    failed = feed.run()
    blocker.rmdir()
    later = feed.run(now=feed.now + FIVE)

    assert (failed.published, failed.failed) == ([], ["100"])
    assert (later.published, later.failed) == (["100"], [])
    assert set(_listed(feed.store)) == {"100"}
