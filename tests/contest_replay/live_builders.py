"""A synthetic contest fed to the live replay job one snapshot and one run at a time."""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any

from dk_results.contest_replay import LiveReport, publish_live_replays
from dk_results.contest_replay.assemble import build_replay
from dk_results.contest_replay.timeline import Timeline
from tests.contest_replay.replay_builders import FIVE, START, MemoryStore, slots, sport, vip

LIVE = "results/live-replay/100.json"
HIDDEN = (("CPT", "qb"), ("FLEX", None))
SHOWN = (("CPT", "qb"), ("FLEX", "rb"))


def payload(
    i: int,
    *,
    contest_id: str = "100",
    state: str = "live",
    cash: float | None = None,
    start: datetime.datetime = START,
    max_entries: int | None = None,
) -> dict[str, Any]:
    """The contest at step ``i``: points that rise and fall, a lineup revealed at step 2."""
    line = 40.0 + i if cash is None else cash
    lineup = slots(*(HIDDEN if i < 2 else SHOWN))
    return sport(
        contest_id=contest_id,
        cash=line,
        vips=[vip("a", 38 + i + (15 if (i // 6) % 2 else 0), lineup, 1 + i % 3)],
        points={"qb": float(i), "rb": float(i // 2), "wr": float(i // 3)},
        state=state,
        start=start,
        max_entries=max_entries,
    )


class Feed:
    """A store, a state directory and a clock that follows the newest snapshot."""

    def __init__(self, directory: Path, start: datetime.datetime = START) -> None:
        self.store = MemoryStore()
        self.directory = directory / "live_replay"
        self.start = start
        self.now = start
        self.snapshots: list[str] = []

    def add(self, i: int, *payloads: dict[str, Any], sports: dict[str, Any] | None = None) -> str:
        """Snapshot number ``i``, five minutes apart: contest 100 at step ``i`` unless told otherwise."""
        at = self.start + i * FIVE
        self.now = at + datetime.timedelta(minutes=1)
        body = sports or {"nflshowdown": payloads[0] if payloads else payload(i)}
        key = self.store.add_snapshot(at, body)
        self.snapshots.append(key)
        return key

    def run(self, **kwargs: Any) -> LiveReport:
        return publish_live_replays(self.store, self.directory, kwargs.pop("now", self.now), **kwargs)

    def feed(self, count: int, first: int = 0) -> None:
        """``count`` snapshots with a run after each."""
        for i in range(first, first + count):
            self.add(i)
            self.run()

    def live(self, contest_id: str = "100") -> dict[str, Any]:
        return self.store.objects[f"results/live-replay/{contest_id}.json"]

    def from_scratch(self, contest_id: str = "100") -> dict[str, Any]:
        """The live file built in one go from the stored snapshots themselves."""
        timeline = Timeline(contest_id)
        for key in self.snapshots:
            timeline.add(self.store.objects[key])
        return {**build_replay(timeline, completed_at=None, entry_count=timeline.max_entries), "live": True}
