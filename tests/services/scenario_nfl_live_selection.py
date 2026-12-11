"""NFL live-selection golden scenario: no explicit contest ID, the contest DB supplies the contest metadata.

The mid-slate DraftKings payloads are reused; only the contest resolution differs from ``nfl_mid_slate``.
"""

from __future__ import annotations

import tempfile
from contextlib import ExitStack
from typing import Any
from unittest.mock import patch

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3 import collector
from tests.services.collector_edges import _FakeContestDB
from tests.services.scenario_nfl_mid_slate import (
    _NFL_ENTRIES,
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
# candidate summary re-sorts them by contest_id ascending instead, listing 300590 and 300598 first.
_LIVE_CANDIDATES = (
    (_LIVE_DK_ID, "NFL $50 Double Up [Single Entry]", 50, "2026-10-04T13:00:00", 20, 0),
    (300598, "NFL $50 Double Up [Turbo]", 50, "2026-10-04T13:00:00", 20, 0),
    (300590, "NFL $50 Double Up [Early]", 50, "2026-10-04T12:00:00", 20, 0),
    (300620, "NFL $25 Double Up", 25, "2026-10-04T13:00:00", 100, 0),
    (300630, "NFL $10 Double Up", 10, "2026-10-04T13:00:00", 500, 1),
)


def _live_contest_db() -> _FakeContestDB:
    """The contest DB as live selection reads it today: a bare by-ID row, the rest from the side reads."""
    row = ContestRow(
        dk_id=_LIVE_DK_ID,
        name="NFL $50 Double Up [Single Entry]",
        draft_group=154300,
        positions_paid=10,
        start_date="2026-10-04T13:00:00",
        entry_fee=50,
        entries=20,
    )
    return _FakeContestDB(
        by_id=row,
        live=(_LIVE_DK_ID, row.name, row.draft_group, row.positions_paid, row.start_date),
        candidates=list(_LIVE_CANDIDATES),
        state=("COMPLETED", 1),
        # total_prizes, entries (capacity), max_entry_count (per-user limit), entry_count
        contract=(1000, 20, 1, 20),
        completed_at="2026-10-05T04:12:30Z",
    )


def _nfl_live_selection_bundle() -> dict[str, Any]:
    """NFL contest chosen by live selection, with state, metadata and ``completed_at`` from the contest DB."""
    vip_lineups = {entry: lineup for _rank, entry, user, _pmr, _pts, lineup in _NFL_ENTRIES if user in _NFL_VIPS}
    dk = _NflDraftKings(
        _nfl_standings_rows(),
        _nfl_leaderboard(),
        {entry: _nfl_scorecards(lineup) for entry, lineup in vip_lineups.items()},
    )
    real_collect = collector._collect_source_snapshot
    with ExitStack() as stack:
        stack.enter_context(patch.object(collector, "SALARY_DIR", stack.enter_context(tempfile.TemporaryDirectory())))
        stack.enter_context(patch.object(collector, "load_vips", lambda: list(_NFL_VIPS)))
        stack.enter_context(
            patch.object(
                collector,
                "_collect_source_snapshot",
                lambda **kwargs: real_collect(dk=dk, contest_db=_live_contest_db(), **kwargs),
            )
        )
        return collector.collect_snapshot(sport="NFL", contest_id=None, standings_limit=_NFL_STANDINGS_LIMIT).bundle
