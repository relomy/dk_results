"""Which contests get a replay, and what stops one."""

from __future__ import annotations

import datetime

from dk_results.cli.contest_replay import main
from tests.contest_replay.replay_builders import FIVE, NOW, START, MemoryStore, iso, run, slots, sport, vip

LINEUP = (("CPT", "qb"), ("FLEX", "rb"))
KEY = "results/replay/100.json"


def _payload(contest_id="100", state="live"):
    return sport(contest_id=contest_id, vips=[vip("a", 50, slots(*LINEUP))], state=state)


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

    assert [(b.contest_id, b.steps, b.ends_final, b.unfinished_pct) for b in report.built] == [("100", 30, True, 0.0)]
    assert report.built[0].size_bytes > 0
    assert store.uploaded == []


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
    assert f"could not read {keys[7]}" in caplog.text
    assert [built.steps for built in retried.built] == [30]


def test_a_snapshot_the_manifest_lists_but_the_bucket_lacks_publishes_nothing() -> None:
    store, keys = _finished_store()
    del store.objects[keys[7]]

    assert (run(store).failed, store.uploaded) == (["100"], [])


def test_a_failed_lookup_of_the_replay_file_skips_the_contest() -> None:
    store, _ = _finished_store()
    store.broken = {KEY}

    assert (run(store).failed, store.uploaded) == (["100"], [])


def test_the_limit_takes_the_newest_contests_first() -> None:
    store = MemoryStore()
    for hours, contest_id in enumerate(("1", "2", "3")):
        at = START + datetime.timedelta(hours=hours * 6)
        store.add_snapshot(at, {"nflshowdown": _payload(contest_id)})

    report = run(store, completed={i: iso(START + datetime.timedelta(hours=int(i) * 6)) for i in "123"}, limit=2)

    assert [built.contest_id for built in report.built] == ["3", "2"]


def test_the_command_reports_success(caplog) -> None:
    store, _ = _finished_store()

    with caplog.at_level("INFO"):
        code = main(["--dry-run"], store=store, completed_at_of=lambda _id: None, now=NOW)

    assert code == 0
    assert "dry_run=True found=1 already_published=0 waiting=0 built=1 not_final=0 failed=0" in caplog.text
    assert store.uploaded == []


def test_the_command_fails_when_a_manifest_cannot_be_read() -> None:
    store, _ = _finished_store()
    store.broken = {"manifest/2026-12-13.json"}

    assert main([], store=store, completed_at_of=lambda _id: None, now=NOW) == 1
    assert store.uploaded == []
