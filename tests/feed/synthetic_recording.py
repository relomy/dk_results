"""Record the NFL mid-slate golden scenario through the feed's recorder.

The committed ``tests/feed/recorded_run/`` is this scenario's recording until a real Pi run replaces
it. Regenerate it with::

    uv run python -m tests.feed.synthetic_recording
"""

from __future__ import annotations

import os
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from dk_results.feed.record_run import record_live_snapshot
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.feed.replay_dk import FakeSender, FakeSheet
from tests.services.scenario_nfl_mid_slate import (
    _NFL_ENTRIES,
    _NFL_NOW,
    _NFL_STANDINGS_LIMIT,
    _NFL_VIPS,
    _nfl_leaderboard,
    _nfl_scorecards,
    _nfl_standings_rows,
    _NflDraftKings,
)

RECORDING_DIR = Path(__file__).parent / "recorded_run"
_DK_ID = 300400


def _scenario_dk() -> _NflDraftKings:
    vip_lineups = {entry: lineup for _rank, entry, user, _pmr, _pts, lineup in _NFL_ENTRIES if user in _NFL_VIPS}
    return _NflDraftKings(
        _nfl_standings_rows(),
        _nfl_leaderboard(),
        {entry: _nfl_scorecards(lineup) for entry, lineup in vip_lineups.items()},
    )


def _scenario_contest_db(path: Path) -> ContestDatabase:
    db = ContestDatabase(str(path))
    db.ensure_schema()
    db.conn.execute(
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, positions_paid, "
        "entry_fee, entry_count, max_entry_count, completed, status) "
        "VALUES (?, 'NFL', 'NFL $50 Double Up [Single Entry]', '2026-10-04 13:00:00', 154300, 1000, 20, 10, 50, 0, 1, "
        "0, 'LIVE')",
        (_DK_ID,),
    )
    db.conn.commit()
    return db


@contextmanager
def _state_dir(path: Path) -> Generator[None]:
    """The processor's bonus announcements open the contests DB at ``DFS_STATE_DIR``."""
    previous = os.environ.get("DFS_STATE_DIR")
    os.environ["DFS_STATE_DIR"] = str(path)
    try:
        yield
    finally:
        if previous is None:
            del os.environ["DFS_STATE_DIR"]
        else:
            os.environ["DFS_STATE_DIR"] = previous


def record_scenario(out_dir: Path) -> dict[str, Any] | None:
    """Run ``record_live_snapshot`` over the scenario's stubbed DraftKings and contest DB into ``out_dir``."""
    with tempfile.TemporaryDirectory() as scratch, _state_dir(Path(scratch)):
        db = _scenario_contest_db(Path(scratch) / "contests.db")
        salary_dir = Path(scratch)

        def make_processor(dk: Any) -> SportProcessor:
            config = SportProcessorConfig(salary_dir=scratch, contest_dir=scratch, cookies_file=f"{scratch}/cookies")
            return SportProcessor(
                contest_db=db,
                dk=dk,
                sheet_factory=lambda _sport: FakeSheet(),
                bonus_sender=FakeSender(),
                config=config,
                now=_NFL_NOW.astimezone(ZoneInfo("America/New_York")),
                vips=list(_NFL_VIPS),
            )

        @contextmanager
        def open_sources(dk: Any) -> Generator[SnapshotSources]:
            yield SnapshotSources(
                dk=dk, contest_db=db, now=lambda: _NFL_NOW, salary_dir=salary_dir, vips=tuple(_NFL_VIPS)
            )

        return record_live_snapshot(
            ["NFL"],
            out_dir=out_dir,
            standings_limit=_NFL_STANDINGS_LIMIT,
            producer_commit=None,
            contest_db=db,
            dk=_scenario_dk(),
            make_processor=make_processor,
            open_sources=open_sources,
        )


if __name__ == "__main__":
    record_scenario(RECORDING_DIR)
    sys.stdout.write(f"recorded into {RECORDING_DIR}\n")
