"""The replaceable edges the snapshot collector reads through: DraftKings, the contest DB and DataGolf.

The DraftKings and contest DB ports list only what the collector calls, so a test fake can stand in
for the real ``DraftKings`` client or ``ContestDatabase`` and type-check against the same seam; the
DataGolf edge is the fetch behind ``LiveGolfSource``. ``SnapshotSources`` carries them, with the clock
and the config values, into ``collect_snapshot``.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from dk_results.vip_lineups import DkHttpPort


class SnapshotDkPort(DkHttpPort, Protocol):
    """DraftKings reads the collector makes, plus the VIP lineup fetch surface of ``DkHttpPort``."""

    def get_contest_detail(self, dk_id: int, /) -> dict[str, Any]: ...
    def get_draftables(self, draft_group: int, /) -> dict[str, Any]: ...
    def download_salary_csv(self, sport: str, draft_group: int, filename: str, /) -> None: ...
    def download_contest_rows(
        self,
        contest_id: int,
        /,
        *,
        timeout: int = 30,
        cookies_dump_file: str | None = None,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None: ...


class SnapshotContestDbPort(Protocol):
    """Contest database reads the collector makes: the full row by ID and the live candidates in selection order."""

    def get_contest_by_id(self, dk_id: int, /) -> ContestRow | None: ...
    def get_live_contest_candidates(
        self, sport: str, /, *, entry_fee: int, keyword: str, limit: int
    ) -> list[LiveContestCandidate]: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class SnapshotSources:
    """Everything the collector reads from outside: the ports, the clock, and two config values.

    ``contest_db`` is None to run without a contest DB; the collector never opens one itself. ``now``
    returns a tz-aware datetime. ``salary_dir`` is where the salary CSV is saved and read back, and
    ``vips`` is the loaded VIP list. ``live_golf`` is None to run without Live golf.
    """

    dk: SnapshotDkPort
    contest_db: SnapshotContestDbPort | None
    now: Callable[[], datetime.datetime]
    salary_dir: Path
    vips: tuple[str, ...]
    live_golf: LiveGolfSource | None = None
