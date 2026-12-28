"""The replay file's and the replay list's exported schemas and synthetic goldens.

``contract/replay-goldens/showdown.json`` and ``showdown-live.json`` are built by the real jobs from the
snapshots below, and ``contract/replay-list-goldens/replays.json`` is the list they keep. After an intentional change
to a file, rewrite it with ``UPDATE_GOLDENS=1 uv run pytest tests/contest_replay``.
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path

from dk_results.cli.export_snapshot_schema import main
from dk_results.contest_replay import LIST_KEY, LOCK_NAME, Replay, ReplayList, publish_live_replays
from dk_results.paths import repo_file
from dk_results.services.json_stable import to_stable_json
from tests.contest_replay.replay_builders import FIVE, START, MemoryStore, run, slots, sport, vip

COMMITTED_SCHEMA = repo_file("contract", "replay.schema.json")
GOLDEN = repo_file("contract", "replay-goldens", "showdown.json")
LIVE_GOLDEN = repo_file("contract", "replay-goldens", "showdown-live.json")
COMMITTED_LIST_SCHEMA = repo_file("contract", "replay-list.schema.json")
LIST_GOLDEN = repo_file("contract", "replay-list-goldens", "replays.json")


def _golden_snapshots(store: MemoryStore, count: int | None = None) -> None:
    """A short showdown: a reveal, a late swap, a Captain, a gap, a fall and a crossing that holds."""
    hidden = slots(("CPT", "qb"), ("FLEX", None), ("FLEX", "k"))
    revealed = slots(("CPT", "qb"), ("FLEX", "rb"), ("FLEX", "k"))
    swapped = slots(("CPT", "qb"), ("FLEX", "rb"), ("FLEX", "te"))
    # (VIP points, rank, lineup, cash line, players' points)
    frames = [
        (40, 8, hidden, 38.0, {"qb": 20, "k": 10}),
        (52, 4, revealed, 46.0, {"qb": 24, "rb": 6, "k": 10, "wr": 4}),
        (52, 12, revealed, 66.0, {"qb": 24, "rb": 6, "k": 10, "wr": 22}),
        (52, 12, swapped, 67.0, {"qb": 24, "rb": 6, "k": 10, "wr": 23}),
        (52, 12, swapped, 67.0, {"qb": 24, "rb": 6, "k": 10, "wr": 23}),
        (52, 12, swapped, 67.0, {"qb": 24, "rb": 6, "k": 10, "wr": 23}),
        (73, 3, swapped, 68.0, {"qb": 38, "rb": 6, "k": 10, "wr": 23}),
        (75, 3, swapped, 68.0, {"qb": 38, "rb": 8, "k": 10, "wr": 23}),
        (76, 3, swapped, 69.0, {"qb": 38, "rb": 9, "k": 10, "wr": 23}),
        (76, 2, swapped, 69.0, {"qb": 38, "rb": 9, "k": 10, "wr": 23}),
    ]
    for i, (points, rank, lineup, cash, scored) in enumerate(frames[:count]):
        at = START + i * FIVE + (datetime.timedelta(minutes=15) if i >= 4 else datetime.timedelta())
        payload = sport(
            cash=cash,
            vips=[vip("9000000001", points, lineup, rank)],
            points=scored,
            max_entries=500,
            state="completed" if i == len(frames) - 1 else "live",
        )
        store.add_snapshot(at, {"nflshowdown": payload})


def _golden_replay() -> dict:
    store = MemoryStore()
    _golden_snapshots(store)
    store.objects["results/recent.json"] = {
        "contests": [{"contest_id": "100", "entry_count": 367, "completed_at": "2026-12-13T22:00:00Z"}]
    }
    run(store)
    return store.objects["results/replay/100.json"]


def test_the_rebuilt_replay_matches_the_committed_golden() -> None:
    rebuilt = to_stable_json(_golden_replay())
    if os.environ.get("UPDATE_GOLDENS") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(rebuilt, encoding="utf-8")

    assert GOLDEN.read_text() == rebuilt


def _golden_live_replay(directory: Path) -> dict:
    """The same showdown after its eighth snapshot, as the live job publishes it."""
    store = MemoryStore()
    _golden_snapshots(store, 8)
    now = START + datetime.timedelta(hours=1)
    while publish_live_replays(store, directory, now).backfilling:
        pass
    return store.objects["results/live-replay/100.json"]


def test_the_rebuilt_live_replay_matches_the_committed_golden(tmp_path: Path) -> None:
    rebuilt = to_stable_json(_golden_live_replay(tmp_path))
    if os.environ.get("UPDATE_GOLDENS") == "1":
        LIVE_GOLDEN.write_text(rebuilt, encoding="utf-8")

    golden = json.loads(LIVE_GOLDEN.read_text())
    Replay.model_validate(golden)
    assert LIVE_GOLDEN.read_text() == rebuilt
    assert (golden["live"], golden["ends_final"], len(golden["steps"])) == (True, False, 8)
    assert (golden["entry_count"], "live" in json.loads(GOLDEN.read_text())) == (500, False)


def test_the_golden_passes_the_contract_and_shows_each_case() -> None:
    golden = json.loads(GOLDEN.read_text())
    Replay.model_validate(golden)
    (entry,) = golden["vips"]

    assert [lineup["from_step"] for lineup in entry["lineups"]] == [0, 1, 3]
    assert {point["kind"] for point in entry["turning_points"]} == {"out_of_cash", "into_cash"}
    assert [step["gap_before"] for step in golden["steps"]].count(True) == 1
    assert (golden["ends_final"], golden["entry_count"]) == (True, 367)


def _export(tmp_path: Path) -> str:
    out = tmp_path / "replay.schema.json"
    assert main(["--replay", "--out", str(out)]) == 0
    return out.read_text()


def test_the_committed_replay_schema_is_fresh(tmp_path: Path) -> None:
    exported = _export(tmp_path)

    assert COMMITTED_SCHEMA.read_text() == exported, (
        "contract/replay.schema.json is stale; run `uv run python export_snapshot_schema.py --replay`"
    )
    assert json.loads(exported)["title"] == "Replay"


def _golden_list(directory: Path) -> dict:
    """Two contests the live job follows to their end, one without VIPs, then the finished showdown."""
    live = MemoryStore()
    ended = START + datetime.timedelta(hours=4)
    lineup = slots(("CPT", "qb"), ("FLEX", "rb"))
    for i, state in enumerate(("live", "completed")):
        vips = [vip("9000000002", 41.5, lineup, 120), vip("9000000003", 66.25, lineup, 7)]
        live.add_snapshot(
            ended - FIVE + i * FIVE,
            {
                "nba": sport(contest_id="200", vips=vips, state=state, max_entries=500),
                "nfl": sport(contest_id="300", state=state, max_entries=100),
            },
        )
        publish_live_replays(live, directory / "live_replay", ended + i * FIVE)
    store = MemoryStore()
    _golden_snapshots(store)
    store.objects["results/recent.json"] = {
        "contests": [{"contest_id": "100", "entry_count": 367, "completed_at": "2026-12-13T22:00:00Z"}]
    }
    store.objects[LIST_KEY] = live.objects[LIST_KEY]
    run(store, list_lock=directory / LOCK_NAME)
    return store.objects[LIST_KEY]


def test_the_rebuilt_replay_list_matches_the_committed_golden(tmp_path: Path) -> None:
    rebuilt = to_stable_json(_golden_list(tmp_path))
    if os.environ.get("UPDATE_GOLDENS") == "1":
        LIST_GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        LIST_GOLDEN.write_text(rebuilt, encoding="utf-8")

    golden = json.loads(LIST_GOLDEN.read_text())
    ReplayList.model_validate(golden)
    assert LIST_GOLDEN.read_text() == rebuilt
    items = golden["replays"]
    assert [(i["contest_id"], i.get("live", False), len(i["vips"])) for i in items] == [
        ("300", True, 0),
        ("200", True, 2),
        ("100", False, 1),
    ]


def test_the_committed_replay_list_schema_is_fresh(tmp_path: Path) -> None:
    out = tmp_path / "replay-list.schema.json"

    assert main(["--replay-list", "--out", str(out)]) == 0

    assert COMMITTED_LIST_SCHEMA.read_text() == out.read_text(), (
        "contract/replay-list.schema.json is stale; run `uv run python export_snapshot_schema.py --replay-list`"
    )
