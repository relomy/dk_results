"""Run the live snapshot build once, recording the DraftKings calls it makes and what it produced."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import Any

from dk_results.cli.db_main import build_live_snapshot
from dk_results.domain.sport import get_sport_choices
from dk_results.feed.dk_recording import (
    RecordedClock,
    Recording,
    RecordingDraftKings,
    read_contest_rows,
    write_recording,
)
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor

logger = logging.getLogger(__name__)


def record_live_snapshot(
    sport_names: list[str],
    *,
    out_dir: Path,
    standings_limit: int,
    producer_commit: str | None,
    contest_db: ContestDatabase,
    dk: Any,
    make_processor: Callable[[Any], SportProcessor],
    open_sources: Callable[[Any], AbstractContextManager[SnapshotSources]],
) -> dict[str, Any] | None:
    """``build_live_snapshot`` as the feed runs it, with ``dk`` wrapped in a recorder.

    ``make_processor`` and ``open_sources`` each build their half of the run around the recorder they
    are given, so the processor and the collector share it. Nothing about the run changes: the
    processor still writes sheets and sends Discord messages as it was built to. The recording is
    written to ``out_dir`` only when the build produces a payload.
    """
    contests = read_contest_rows(contest_db.conn, sorted({get_sport_choices()[name].name for name in sport_names}))
    recorder = RecordingDraftKings(dk)
    seen: dict[str, Any] = {}

    @contextmanager
    def recording_sources():
        with open_sources(recorder) as sources:
            seen["clock"] = RecordedClock(sources.now)
            seen["vips"] = list(sources.vips)
            yield dataclasses.replace(sources, now=seen["clock"])

    payload = build_live_snapshot(
        sport_names,
        standings_limit=standings_limit,
        producer_commit=producer_commit,
        processor=make_processor(recorder),
        contest_db=contest_db,
        open_sources=recording_sources,
    )
    if payload is None:
        logger.info("recording skipped: no live contests selected")
        return None
    write_recording(
        out_dir,
        Recording(
            sports=list(sport_names),
            standings_limit=standings_limit,
            producer_commit=producer_commit,
            clock=seen["clock"].first,
            vips=seen["vips"],
            contests=contests,
            calls=recorder.calls,
            payload=payload,
        ),
    )
    logger.info("recorded feed run dir=%s calls=%d", out_dir, len(recorder.calls))
    return payload
