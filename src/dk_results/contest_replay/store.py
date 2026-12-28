"""What the replay jobs need of the object store, and where their files are."""

from __future__ import annotations

from typing import Any, Protocol

from dk_results.feed.object_store import ObjectStore


class ReplayStore(ObjectStore, Protocol):
    def put_compact_json(self, key: str, body: dict[str, Any]) -> None: ...

    def list_keys(self, prefix: str) -> list[str]: ...


REPLAY_PREFIX = "results/replay/"
LIVE_REPLAY_PREFIX = "results/live-replay/"


def replay_key(contest_id: str) -> str:
    return f"{REPLAY_PREFIX}{contest_id}.json"


def live_replay_key(contest_id: str) -> str:
    return f"{LIVE_REPLAY_PREFIX}{contest_id}.json"
