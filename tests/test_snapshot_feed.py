from __future__ import annotations

import datetime
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dk_results.cli import snapshot_feed
from dk_results.feed.recent_results import RECENT_KEY
from dk_results.persistence.contestdatabase import ContestDatabase
from tests.clock_lock import fixed_clock
from tests.feed.conftest import FakeStore

ENV_SHA = "fedcba9876543210fedcba9876543210fedcba98"
NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)


@pytest.fixture
def feed_calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[dict[str, Any]]]:
    """Stub every collaborator of ``main`` and record the keyword arguments of each snapshot build."""
    calls: list[dict[str, Any]] = []

    def _build_live_snapshot(sport_names: list[str], **kwargs: Any) -> dict[str, Any]:
        calls.append(kwargs)
        return {"sports": {}}

    monkeypatch.setattr(
        snapshot_feed,
        "load_and_apply_settings",
        lambda: SimpleNamespace(discord_notifications_enabled=False, stat_line_extras_enabled=True),
    )
    monkeypatch.setattr(snapshot_feed, "_alert_if_cookies_stale", lambda notifications_enabled, now: None)
    monkeypatch.setattr(snapshot_feed, "configure_logging", lambda **_: None)
    monkeypatch.setattr(snapshot_feed, "build_live_snapshot", _build_live_snapshot)
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, store: SimpleNamespace(uploaded_keys=[]))
    with fixed_clock(NOW):
        yield calls


class _UnusedDk:
    """DraftKings for a run whose results have nothing to download: any call fails the test."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"unexpected DraftKings call: {name}")


@dataclass
class Edges:
    """What ``main`` reads and writes ``results/recent.json`` through: a store, DraftKings and a contest DB."""

    store: FakeStore
    db: ContestDatabase
    dk: _UnusedDk = field(default_factory=_UnusedDk)

    def main(self, argv: list[str], *, store: FakeStore | None = None) -> int:
        """Run ``snapshot_feed.main`` on these edges, with ``store`` in place of this one's."""
        return snapshot_feed.main(argv, dk=cast(Any, self.dk), store=store or self.store, contest_db=self.db)


@pytest.fixture
def recent() -> Iterator[Edges]:
    db = ContestDatabase(":memory:")
    db.ensure_schema()
    yield Edges(FakeStore(), db)
    db.close()


def test_feed_stamps_the_snapshot_with_the_resolved_producer_commit(
    feed_calls: list[dict[str, Any]], recent: Edges, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DK_RESULTS_COMMIT", ENV_SHA)

    assert recent.main(["-s", "NBA"]) == 0

    assert [(call["producer_commit"], call["now"]) for call in feed_calls] == [(ENV_SHA, NOW)]


def test_feed_resolves_the_producer_commit_once_per_run_from_the_checkout(
    feed_calls: list[dict[str, Any]], recent: Edges, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = "0123456789abcdef0123456789abcdef01234567"
    git_calls: list[list[str]] = []

    def _run_git(args: list[str]) -> str:
        git_calls.append(args)
        return f"{head}\n" if args == ["rev-parse", "HEAD"] else ""

    monkeypatch.delenv("DK_RESULTS_COMMIT", raising=False)
    monkeypatch.setattr(snapshot_feed, "_run_git", _run_git)

    assert recent.main(["-s", "NBA", "NFL"]) == 0

    assert [call["producer_commit"] for call in feed_calls] == [head]
    assert git_calls == [["rev-parse", "HEAD"], ["status", "--porcelain", "--untracked-files=no"]]


def test_feed_stamps_null_when_git_fails(
    feed_calls: list[dict[str, Any]], recent: Edges, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _run_git(args: list[str]) -> str:
        raise FileNotFoundError("git")

    monkeypatch.delenv("DK_RESULTS_COMMIT", raising=False)
    monkeypatch.setattr(snapshot_feed, "_run_git", _run_git)

    assert recent.main(["-s", "NBA"]) == 0

    assert [call["producer_commit"] for call in feed_calls] == [None]


def test_feed_logs_the_upload_once_in_the_pipeline_not_again_in_the_cli(
    feed_calls: list[dict[str, Any]],
    recent: Edges,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setenv("DK_RESULTS_COMMIT", ENV_SHA)
    monkeypatch.setattr(
        snapshot_feed, "run_feed", lambda snapshot, store: SimpleNamespace(uploaded_keys=["snap.json", "latest.json"])
    )

    with caplog.at_level(logging.DEBUG):
        assert recent.main(["-s", "NBA"]) == 0

    assert not any(m.startswith("feed complete") for m in caplog.messages)


STALE = {"contest_id": "9", "completed_at": "2000-01-01T00:00:00Z"}  # long past the 30 days: the update drops it


def test_recent_results_are_updated_after_the_upload_step(
    feed_calls: list[dict[str, Any]], recent: Edges, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FakeStore({"schema_version": 1, "contests": [STALE]})
    puts_at_upload: list[list[str]] = []
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, s: puts_at_upload.append(list(s.puts)))

    assert recent.main(["-s", "NBA"], store=store) == 0

    assert puts_at_upload == [[]]
    assert store.puts == [RECENT_KEY]
    assert store.objects[RECENT_KEY]["contests"] == []
    recent.db.conn.execute("SELECT 1")  # the caller's database is left open


def test_recent_results_are_updated_on_a_run_with_no_live_contest(
    feed_calls: list[dict[str, Any]], recent: Edges, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FakeStore({"schema_version": 1, "contests": [STALE]})
    monkeypatch.setattr(snapshot_feed, "build_live_snapshot", lambda sport_names, **_: None)
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, s: pytest.fail("nothing to upload"))

    assert recent.main(["-s", "NBA"], store=store) == 0

    assert store.puts == [RECENT_KEY]


def test_a_failing_recent_results_update_is_logged_and_does_not_fail_the_feed(
    feed_calls: list[dict[str, Any]],
    recent: Edges,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BrokenStore(FakeStore):
        def get_json(self, key: str) -> dict[str, Any] | None:
            raise RuntimeError("results broke")

    store = BrokenStore()
    uploads: list[Any] = []
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, s: uploads.append(snapshot))

    with caplog.at_level(logging.ERROR):
        assert recent.main(["-s", "NBA"], store=store) == 0

    assert uploads == [{"sports": {}}]
    assert store.puts == []
    assert "recent results update failed" in caplog.messages


def test_the_build_reads_the_last_snapshot_from_the_store_it_publishes_to(
    feed_calls: list[dict[str, Any]], recent: Edges
) -> None:
    recent.store.put_json("snapshots/a.json", {"sports": {}})
    recent.store.put_json("latest.json", {"latest_snapshot_path": "snapshots/a.json"})

    assert recent.main(["-s", "NBA"]) == 0

    assert feed_calls[0]["last_published"]() == {"sports": {}}
