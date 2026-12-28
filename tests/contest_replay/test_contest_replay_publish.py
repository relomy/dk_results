"""Which contests get a replay, and what stops one."""

from __future__ import annotations

import datetime
import io
import json
import logging

from dk_results.cli.contest_replay import main
from dk_results.contest_replay import MIN_STEPS, ContestRecord, publish_replays
from dk_results.feed.r2 import R2ObjectStore
from dk_results.services.json_stable import to_compact_json
from tests.contest_replay.replay_builders import FIVE, NOW, START, MemoryStore, iso, run, slots, sport, vip

LINEUP = (("CPT", "qb"), ("FLEX", "rb"))
KEY = "results/replay/100.json"


def _payload(contest_id="100", state="live", start=START):
    return sport(contest_id=contest_id, vips=[vip("a", 50, slots(*LINEUP))], state=state, start=start)


def _records(caplog, level=None):
    """The command's and the replay package's log messages, of ``level`` only when given."""
    return [
        r.message
        for r in caplog.records
        if r.message.startswith("contest_replay") and (level is None or r.levelno == level)
    ]


def _published_size(store, contest_id="100"):
    return len(to_compact_json(store.objects[f"results/replay/{contest_id}.json"]).encode())


def _finished_store(steps=30):
    store = MemoryStore()
    keys = [
        store.add_snapshot(START + i * FIVE, {"nflshowdown": _payload(state="completed" if i == steps - 1 else "live")})
        for i in range(steps)
    ]
    return store, keys


def _switched_store():
    """The feed follows contest 100, then switches to contest 200, which completes."""
    store = MemoryStore()
    for i in range(60):
        contest_id = "100" if i < 30 else "200"
        state = "completed" if i == 59 else "live"
        store.add_snapshot(START + i * FIVE, {"nflshowdown": _payload(contest_id, state)})
    return store


def test_a_published_contest_is_not_built_again() -> None:
    store, _ = _finished_store()

    first, second = run(store), run(store)

    assert [built.contest_id for built in first.built] == ["100"]
    assert (second.built, second.already_published, store.uploaded) == ([], 1, [KEY])


def test_a_dry_run_builds_and_publishes_nothing() -> None:
    store, _ = _finished_store()

    report = run(store, dry_run=True)
    uploaded_by_the_dry_run = list(store.uploaded)
    run(store)

    assert [(b.contest_id, b.steps, b.ends_final, b.unfinished_pct) for b in report.built] == [("100", 30, True, 0.0)]
    assert report.built[0].size_bytes == _published_size(store)
    assert uploaded_by_the_dry_run == []


class _ReadOnlyClient:
    """A boto3 client stand-in that notes every call, so a write or delete of any kind shows up."""

    def __init__(self, store: MemoryStore) -> None:
        self.calls: set[str] = set()
        self._store = store

    def __getattr__(self, name: str):
        def call(**kwargs):
            self.calls.add(name)
            body = self._store.objects.get(kwargs["Key"])
            if body is None:
                raise _MissingKey
            return {"Body": io.BytesIO(json.dumps(body).encode())}

        return call


class _MissingKey(Exception):
    def __init__(self) -> None:
        super().__init__()
        self.response = {"Error": {"Code": "NoSuchKey"}}


def test_a_dry_run_only_reads_from_the_bucket() -> None:
    client = _ReadOnlyClient(_finished_store()[0])

    code = main(["--dry-run"], store=R2ObjectStore(client, "bucket"), record_of=lambda _: ContestRecord(), now=NOW)

    assert (code, client.calls) == (0, {"get_object"})


def test_entry_count_comes_from_recent_results() -> None:
    store, _ = _finished_store()
    store.objects["results/recent.json"] = {
        "contests": [{"contest_id": "100", "entry_count": 367, "completed_at": "2026-12-13T22:00:00Z"}]
    }

    run(store)

    assert store.objects[KEY]["entry_count"] == 367


def test_a_contest_the_feed_switched_away_from_ends_not_final() -> None:
    store = _switched_store()

    run(store, completed={"100": "2026-12-13T23:00:00Z"})

    left = store.objects[KEY]
    assert (left["ends_final"], left["completed_at"], len(left["steps"])) == (False, "2026-12-13T23:00:00Z", 30)
    assert store.objects["results/replay/200.json"]["ends_final"] is True


def test_a_contest_nothing_reports_completed_waits_five_days() -> None:
    store = _switched_store()

    early = run(store)
    late = run(store, now=NOW + datetime.timedelta(days=3))

    assert (early.waiting, [b.contest_id for b in early.built]) == (1, ["200"])
    assert [b.contest_id for b in late.built] == ["100"]
    assert store.objects[KEY]["completed_at"] is None


def test_a_cancelled_contest_has_no_replay() -> None:
    store = MemoryStore()
    store.add_snapshot(START, {"nflshowdown": _payload(state="cancelled")})

    report = run(store, now=NOW + datetime.timedelta(days=3))

    assert (report.found, store.uploaded) == (0, [])


def test_a_contest_older_than_thirty_days_is_left_alone() -> None:
    store, _ = _finished_store()

    report = run(store, now=START + datetime.timedelta(days=31))

    assert (report.built, store.uploaded) == ([], [])


def test_a_failed_snapshot_read_publishes_nothing_and_the_next_run_tries_again(caplog) -> None:
    store, keys = _finished_store()
    store.broken = {keys[7]}

    failed = run(store)
    store.broken = set()
    retried = run(store)

    assert (failed.failed, failed.built) == (["100"], [])
    assert _records(caplog, logging.WARNING) == [f"contest_replay could not read {keys[7]}"]
    assert [built.steps for built in retried.built] == [30]


def test_a_snapshot_the_manifest_lists_but_the_bucket_lacks_publishes_nothing() -> None:
    store, keys = _finished_store()
    del store.objects[keys[7]]

    assert (run(store).failed, store.uploaded) == (["100"], [])


def test_snapshots_the_bucket_has_expired_are_no_error_and_cost_only_the_contest_they_cut() -> None:
    """Contest 100 lost its start to expiry; contest 200, which began later, is whole."""
    store = MemoryStore()
    keys = []
    for i in range(80):
        contest_id = "100" if i < 40 else "200"
        state = "completed" if i in (39, 79) else "live"
        payload = _payload(contest_id, state, START if i < 40 else START + 40 * FIVE)
        keys.append(store.add_snapshot(START + i * FIVE, {"nflshowdown": payload}))
    for key in keys[:10]:
        del store.objects[key]

    report = run(store, completed={"100": iso(START + 39 * FIVE), "200": iso(START + 79 * FIVE)})

    assert (report.unread_samples, report.start_expired, report.failed) == (0, 1, [])
    assert [built.contest_id for built in report.built] == ["200"]


def test_a_cut_contest_is_left_out_when_its_sport_was_paused_where_the_stored_snapshots_begin() -> None:
    """The first 25 snapshots are gone; the NFL contest paused from the 20th to the 30th while NBA ran on."""
    store = MemoryStore()
    keys = []
    for i in range(80):
        sports = {"nba": _payload("300", start=START + 25 * FIVE)}
        if i < 20 or i >= 30:
            sports["nflshowdown"] = _payload(state="completed" if i == 79 else "live")
        keys.append(store.add_snapshot(START + i * FIVE, sports))
    for key in keys[:25]:
        del store.objects[key]

    report = run(store, completed={"100": iso(START + 79 * FIVE), "300": iso(START + 79 * FIVE)})

    assert (report.start_expired, report.failed) == (1, [])
    assert [built.contest_id for built in report.built] == ["300"]


def test_a_first_stretch_that_no_sample_saw_is_still_in_the_replay() -> None:
    """Contest 100 at snapshots 5 to 19 and from the 60th on; 200 before and between. No sample is in 5 to 19."""
    store = MemoryStore()
    for i in range(120):
        contest_id = "100" if 5 <= i < 20 or i >= 60 else "200"
        state = "completed" if i == 119 else "live"
        store.add_snapshot(START + i * FIVE, {"nflshowdown": _payload(contest_id, state)})

    run(store, completed={"100": iso(START + 119 * FIVE), "200": iso(START + 59 * FIVE)})

    steps = store.objects[KEY]["steps"]
    assert (steps[0]["at"], len(steps)) == (iso(START + 5 * FIVE), 75)


def test_a_contest_recent_results_does_not_list_waits_two_days() -> None:
    store, _ = _finished_store()
    completed_at = START + datetime.timedelta(hours=4)

    early = run(store, now=completed_at + datetime.timedelta(hours=47))
    late = run(store, now=completed_at + datetime.timedelta(hours=49))

    assert (early.waiting, early.built) == (1, [])
    assert [built.contest_id for built in late.built] == ["100"]


def test_a_failed_lookup_of_the_replay_file_skips_the_contest(caplog) -> None:
    store, _ = _finished_store()
    store.broken = {KEY}

    assert (run(store).failed, store.uploaded) == (["100"], [])
    assert _records(caplog, logging.WARNING) == ["contest_replay contest_id=100 lookup failed"]


def test_the_limit_takes_the_newest_contests_first() -> None:
    store = MemoryStore()
    for hours, contest_id in enumerate(("1", "2", "3")):
        at = START + datetime.timedelta(hours=hours * 6)
        store.add_snapshot(at, {"nflshowdown": _payload(contest_id)})

    report = run(store, completed={i: iso(START + datetime.timedelta(hours=int(i) * 6)) for i in "123"}, limit=2)

    assert [built.contest_id for built in report.built] == ["3", "2"]


def test_a_contest_under_the_minimum_is_not_published_and_uses_up_no_limit(caplog) -> None:
    """The newer contest has 11 snapshots, one short of the minimum; the older one has 12."""
    store = MemoryStore()
    for contest_id, first, count in (("100", 0, 12), ("200", 40, 11)):
        for i in range(first, first + count):
            state = "completed" if i == first + count - 1 else "live"
            store.add_snapshot(START + i * FIVE, {"nflshowdown": _payload(contest_id, state)})
    completed = {"100": iso(START + 11 * FIVE), "200": iso(START + 50 * FIVE)}

    report = run(store, completed=completed, limit=1, max_attempts=1, min_steps=MIN_STEPS)

    assert (report.too_short, report.failed) == (1, [])
    assert [built.contest_id for built in report.built] == ["100"]
    assert store.uploaded == [KEY]
    with caplog.at_level("INFO"):
        code = main(["--dry-run"], store=store, record_of=lambda i: ContestRecord(completed[i]), now=NOW)
    assert code == 0
    assert "contest_replay contest_id=200 too_short steps=11" in _records(caplog)


def test_the_log_says_how_late_a_replay_starts(caplog) -> None:
    store, _ = _finished_store()
    start = START - datetime.timedelta(minutes=45)
    for body in store.objects.values():
        for payload in body.get("sports", {}).values():
            payload["contests"][0]["start_time"] = iso(start)

    with caplog.at_level("INFO"):
        main(["--dry-run"], store=store, record_of=lambda _id: ContestRecord(), now=NOW)

    (line,) = [m for m in _records(caplog) if m.startswith("contest_replay contest_id=100 ")]
    assert line.split(" start_delay_min=")[1].split()[0] == "45"


def test_the_command_reports_success(caplog) -> None:
    store, _ = _finished_store()

    with caplog.at_level("INFO"):
        code = main(["--dry-run"], store=store, record_of=lambda _id: ContestRecord(), now=NOW)

    assert (code, store.uploaded) == (0, [])
    (summary,) = [m for m in _records(caplog) if m.startswith("contest_replay done ")]
    run(store)
    assert summary.rsplit(" seconds=", 1)[0] == (
        "contest_replay done dry_run=True found=1 already_published=0 waiting=0 built=1 not_final=0 failed=0 "
        f"failed_ids=- unread_samples=0 start_expired=0 too_short=0 bytes={_published_size(store)}"
    )


def test_the_command_fails_when_a_manifest_cannot_be_read() -> None:
    store, _ = _finished_store()
    store.broken = {"manifest/2026-12-13.json"}

    assert main([], store=store, record_of=lambda _id: ContestRecord(), now=NOW) == 1
    assert store.uploaded == []


def test_a_contest_the_database_cancelled_has_no_replay() -> None:
    store, _ = _finished_store()

    report = publish_replays(store, lambda _id: ContestRecord(cancelled=True), NOW, list_lock=None)

    assert (report.found, store.uploaded) == (0, [])


def test_samples_that_cannot_be_read_are_counted_and_fail_the_command(caplog) -> None:
    """Of 30 snapshots the samples are the 1st, the 25th and the last."""
    store, keys = _finished_store()
    store.broken = set(keys)

    report = run(store)

    assert (report.found, report.unread_samples, store.uploaded) == (0, 3, [])
    assert _records(caplog, logging.WARNING) == [f"contest_replay could not read {keys[i]}" for i in (0, 24, 29)]
    assert main([], store=store, record_of=lambda _id: ContestRecord(), now=NOW) == 1


def test_a_return_to_a_contest_that_no_sample_saw_still_gives_its_final_snapshot() -> None:
    """Contest 100, then 200, then 100 again only between two samples (the 72nd and 96th), where it completes."""
    store = MemoryStore()
    for i in range(100):
        contest_id = "100" if i < 20 or 73 <= i <= 76 else "200"
        state = "completed" if i == 76 else "live"
        store.add_snapshot(START + i * FIVE, {"nflshowdown": _payload(contest_id, state)})

    run(store, completed={"100": iso(START + 76 * FIVE)})

    assert (store.objects[KEY]["ends_final"], len(store.objects[KEY]["steps"])) == (True, 24)


def test_a_contest_without_its_final_snapshot_waits_while_the_fill_can_still_publish_it() -> None:
    store = MemoryStore()
    store.add_snapshot(START, {"nflshowdown": _payload()})
    done = START + datetime.timedelta(hours=1)
    store.objects["results/recent.json"] = {
        "contests": [{"contest_id": "100", "entry_count": 20, "completed_at": iso(done)}]
    }

    early = run(store, now=done + datetime.timedelta(hours=2))
    late = run(store, now=done + datetime.timedelta(hours=19))

    assert (early.waiting, early.built) == (1, [])
    assert [(b.contest_id, b.ends_final) for b in late.built] == [("100", False)]


def test_failures_do_not_make_later_contests_be_skipped(caplog) -> None:
    store = MemoryStore()
    completed = {}
    keys = {}
    for n in range(1, 13):
        at = START + datetime.timedelta(hours=n)
        keys[n] = store.add_snapshot(at, {"nflshowdown": _payload(str(n))})
        completed[str(n)] = iso(at)
    for n in (12, 11, 10, 7):
        store.objects[keys[n]]["sports"]["nflshowdown"]["contests"][0].pop("name")

    report = run(store, completed=completed, limit=5)

    assert [b.contest_id for b in report.built] == ["9", "8", "6", "5", "4"]
    assert report.failed == ["12", "11", "10", "7"]
    assert _records(caplog, logging.WARNING) == [
        f"contest_replay contest_id={n} bad snapshot {keys[n]}" for n in (10, 11, 12, 7)
    ]
