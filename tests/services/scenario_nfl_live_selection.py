"""NFL live-selection golden scenario: no explicit contest ID, the contest DB supplies the contest metadata.

The mid-slate DraftKings payloads are reused; only the contest resolution differs from ``nfl_mid_slate``.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.ports import SnapshotSources
from tests.services.conftest import _FakeContestDB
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

_LIVE_DK_ID = 300600
# The candidates read, in its SQL order: selection_priority, entry_fee desc, entries desc, start_date desc,
# dk_id desc. The first three tie on fee and entries, so start_date and dk_id decide their order; the
# candidate summary keeps it, listing the selected 300600 first.
_LIVE_CANDIDATES = (
    LiveContestCandidate(_LIVE_DK_ID, "NFL $50 Double Up [Single Entry]", 50, "2026-10-04T13:00:00", 20, 0),
    LiveContestCandidate(300598, "NFL $50 Double Up [Turbo]", 50, "2026-10-04T13:00:00", 20, 0),
    LiveContestCandidate(300590, "NFL $50 Double Up [Early]", 50, "2026-10-04T12:00:00", 20, 0),
    LiveContestCandidate(300620, "NFL $25 Double Up", 25, "2026-10-04T13:00:00", 100, 0),
    LiveContestCandidate(300630, "NFL $10 Double Up", 10, "2026-10-04T13:00:00", 500, 1),
)


def _live_contest_db() -> _FakeContestDB:
    """The contest DB live selection reads: the selected contest's full row and the candidates."""
    row = ContestRow(
        dk_id=_LIVE_DK_ID,
        name="NFL $50 Double Up [Single Entry]",
        draft_group=154300,
        positions_paid=10,
        start_date="2026-10-04T13:00:00",
        entry_fee=50,
        entries=20,
        contest_state="COMPLETED",
        contest_completed=1,
        prize_pool=1000,
        max_entries_per_user=1,
        completed_at="2026-10-05T04:12:30Z",
    )
    return _FakeContestDB(by_id=row, candidates=list(_LIVE_CANDIDATES))


def _nfl_live_selection_bundle() -> SourceBundle:
    """NFL contest chosen by live selection, with state, metadata and ``completed_at`` from the contest DB."""
    vip_lineups = {entry: lineup for _rank, entry, user, _pmr, _pts, lineup in _NFL_ENTRIES if user in _NFL_VIPS}
    dk = _NflDraftKings(
        _nfl_standings_rows(),
        _nfl_leaderboard(),
        {entry: _nfl_scorecards(lineup) for entry, lineup in vip_lineups.items()},
    )
    with tempfile.TemporaryDirectory() as salary_dir:
        sources = SnapshotSources(
            dk=dk,
            contest_db=_live_contest_db(),
            now=lambda: _NFL_NOW,
            salary_dir=Path(salary_dir),
            vips=tuple(_NFL_VIPS),
        )
        return collect_snapshot(sport="NFL", contest_id=None, standings_limit=_NFL_STANDINGS_LIMIT, sources=sources)
