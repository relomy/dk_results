from __future__ import annotations

import datetime
import logging
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest

from dk_results.cli import snapshot_feed
from tests.clock_lock import fixed_clock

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
        snapshot_feed, "load_and_apply_settings", lambda: SimpleNamespace(discord_notifications_enabled=False)
    )
    monkeypatch.setattr(snapshot_feed, "_alert_if_cookies_stale", lambda notifications_enabled, now: None)
    monkeypatch.setattr(snapshot_feed, "configure_logging", lambda **_: None)
    monkeypatch.setattr(snapshot_feed, "build_live_snapshot", _build_live_snapshot)
    monkeypatch.setattr(snapshot_feed.R2ObjectStore, "from_env", classmethod(lambda cls: object()))
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, store: SimpleNamespace(uploaded_keys=[]))
    monkeypatch.setattr(snapshot_feed, "_publish_recent_results", lambda store, dk, sport_names, now: None)
    with fixed_clock(NOW):
        yield calls


def test_feed_stamps_the_snapshot_with_the_resolved_producer_commit(
    feed_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DK_RESULTS_COMMIT", ENV_SHA)

    assert snapshot_feed.main(["-s", "NBA"]) == 0

    assert [(call["producer_commit"], call["now"]) for call in feed_calls] == [(ENV_SHA, NOW)]


def test_feed_resolves_the_producer_commit_once_per_run_from_the_checkout(
    feed_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    head = "0123456789abcdef0123456789abcdef01234567"
    git_calls: list[list[str]] = []

    def _run_git(args: list[str]) -> str:
        git_calls.append(args)
        return f"{head}\n" if args == ["rev-parse", "HEAD"] else ""

    monkeypatch.delenv("DK_RESULTS_COMMIT", raising=False)
    monkeypatch.setattr(snapshot_feed, "_run_git", _run_git)

    assert snapshot_feed.main(["-s", "NBA", "NFL"]) == 0

    assert [call["producer_commit"] for call in feed_calls] == [head]
    assert git_calls == [["rev-parse", "HEAD"], ["status", "--porcelain", "--untracked-files=no"]]


def test_feed_stamps_null_when_git_fails(feed_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    def _run_git(args: list[str]) -> str:
        raise FileNotFoundError("git")

    monkeypatch.delenv("DK_RESULTS_COMMIT", raising=False)
    monkeypatch.setattr(snapshot_feed, "_run_git", _run_git)

    assert snapshot_feed.main(["-s", "NBA"]) == 0

    assert [call["producer_commit"] for call in feed_calls] == [None]


def test_feed_logs_the_upload_once_in_the_pipeline_not_again_in_the_cli(
    feed_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DK_RESULTS_COMMIT", ENV_SHA)
    monkeypatch.setattr(
        snapshot_feed, "run_feed", lambda snapshot, store: SimpleNamespace(uploaded_keys=["snap.json", "latest.json"])
    )

    with caplog.at_level(logging.DEBUG):
        assert snapshot_feed.main(["-s", "NBA"]) == 0

    assert not any(m.startswith("feed complete") for m in caplog.messages)


def test_recent_results_are_updated_after_the_upload_step(
    feed_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    store = object()
    monkeypatch.setattr(snapshot_feed.R2ObjectStore, "from_env", classmethod(lambda cls: store))
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, s: order.append("upload"))
    monkeypatch.setattr(
        snapshot_feed,
        "_publish_recent_results",
        lambda s, dk, sports, now: order.append(f"results {s is store} {sports}"),
    )

    assert snapshot_feed.main(["-s", "NBA"]) == 0

    assert order == ["upload", "results True ['NBA']"]


def test_recent_results_are_updated_on_a_run_with_no_live_contest(
    feed_calls: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[Any] = []
    monkeypatch.setattr(snapshot_feed, "build_live_snapshot", lambda sport_names, **_: None)
    monkeypatch.setattr(snapshot_feed, "run_feed", lambda snapshot, store: pytest.fail("nothing to upload"))
    monkeypatch.setattr(snapshot_feed, "_publish_recent_results", lambda s, dk, sports, now: seen.append(s))

    assert snapshot_feed.main(["-s", "NBA"]) == 0

    assert seen == [None]


def test_a_failing_recent_results_update_is_logged_and_does_not_fail_the_feed(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    def boom(*_args: Any, **_kwargs: Any) -> bool:
        raise RuntimeError("results broke")

    monkeypatch.setattr(snapshot_feed, "update_recent_results", boom)

    with caplog.at_level(logging.ERROR):
        snapshot_feed._publish_recent_results(cast(Any, object()), cast(Any, object()), ["NBA"], NOW)

    assert "recent results update failed" in caplog.messages
