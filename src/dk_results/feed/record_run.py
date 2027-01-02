"""Run the live snapshot build once, recording the DraftKings calls it makes and what it produced."""

from __future__ import annotations

import datetime
import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dfs_common import state

from dk_results.domain.sport import get_sport_choices
from dk_results.draftkings import DraftKings
from dk_results.feed.completed_cache import CompletedContestCache
from dk_results.feed.dk_recording import Recording, RecordingDraftKings, read_contest_rows, write_recording
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.feed.published import SnapshotReader
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.snapshot_v3.ports import SnapshotDkPort
from dk_results.stat_lines import StatLines
from dk_results.vip_lineups import load_vips

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunInputs:
    """What a recorded run reads besides DraftKings, kept so a replay can set it up again."""

    sports: list[str]
    standings_limit: int
    producer_commit: str | None
    clock: datetime.datetime
    vips: list[str]
    contests: list[dict[str, Any]]


def contest_rows_for(contest_db: ContestDatabase, sport_names: list[str]) -> list[dict[str, Any]]:
    """The ``contests`` rows a run over ``sport_names`` can read, before it runs."""
    return read_contest_rows(contest_db.conn, sorted({get_sport_choices()[name].name for name in sport_names}))


def record_live_snapshot(
    inner: SnapshotDkPort,
    build: Callable[[SnapshotDkPort], dict[str, Any] | None],
    *,
    inputs: RunInputs,
    out_dir: Path,
) -> dict[str, Any] | None:
    """``build`` run with ``inner`` wrapped in a recorder; the recording goes to ``out_dir``.

    ``build`` gets the recorder as its DraftKings client and returns the payload, so the processor
    and the collector share it. The recording is written only when the build produces a payload.
    """
    recorder = RecordingDraftKings(inner)
    payload = build(recorder)
    if payload is None:
        logger.info("recording skipped: no live contests selected")
        return None
    write_recording(
        out_dir,
        Recording(
            sports=inputs.sports,
            standings_limit=inputs.standings_limit,
            producer_commit=inputs.producer_commit,
            clock=inputs.clock,
            vips=inputs.vips,
            contests=inputs.contests,
            calls=recorder.calls,
            payload=payload,
            scrubbed_fields=recorder.scrubbed_fields,
        ),
    )
    logger.info("recorded feed run dir=%s calls=%d", out_dir, len(recorder.calls))
    return payload


def record_feed_run(
    sport_names: list[str],
    *,
    out_dir: Path,
    standings_limit: int,
    producer_commit: str | None,
    inner: SnapshotDkPort | None = None,
    now: datetime.datetime,
    last_published: SnapshotReader | None = None,
    extras_enabled: bool = True,
) -> dict[str, Any] | None:
    """The feed's ``build_live_snapshot``, production wiring and all, with its DraftKings client recorded.

    Only the client changes: ``inner`` (the real ``DraftKings`` by default) wrapped in a recorder is
    passed as ``build_live_snapshot``'s ``dk``. Sheets, Discord, the contest DB and the VIP list are the
    production ones. The clock (``now``, tz-aware, read once by the entry point):
    it is both the one recorded and the run's ``now``, so a replay at the recorded clock picks the same
    completed-contest fills and salary files. Live contests are still picked by the DB's wall clock.
    """
    run_clock = now
    contest_db = ContestDatabase(str(state.contests_db_path()))
    try:
        contests = contest_rows_for(contest_db, sport_names)
    finally:
        contest_db.close()
    inputs = RunInputs(
        sports=list(sport_names),
        standings_limit=standings_limit,
        producer_commit=producer_commit,
        clock=run_clock,
        vips=load_vips(),
        contests=contests,
    )
    # A fresh completed-contest cache and stat-line state (bar the pair cooldowns): warm ones would leave calls
    # unrecorded.
    with tempfile.TemporaryDirectory() as cache_dir, tempfile.TemporaryDirectory() as lines_dir:
        stat_lines = StatLines.for_recording(Path(lines_dir), extras_enabled=extras_enabled)
        cache = CompletedContestCache(Path(cache_dir))
        return record_live_snapshot(
            inner if inner is not None else DraftKings(),
            lambda dk: build_live_snapshot(
                sport_names,
                standings_limit=standings_limit,
                producer_commit=producer_commit,
                dk=dk,
                now=run_clock,
                completed_cache=cache,
                stat_lines=stat_lines,
                last_published=last_published,
            ),
            inputs=inputs,
            out_dir=out_dir,
        )
