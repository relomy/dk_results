"""Fixtures for the snapshot_v3 collector tests: edge stubs, sources and salary-row builders."""

import datetime
from collections.abc import Callable, Iterable
from pathlib import Path

import pytest

from dk_results.services.snapshot_v3.ports import SnapshotContestDbPort, SnapshotDkPort, SnapshotSources
from tests.services.collector_edges import _FakeContestDB, _FakeDK

# Sunday 2026-10-04, 13:00 in New York: the collector names the salary file DKSalaries_<SPORT>_Sunday.csv.
SNAPSHOT_NOW = datetime.datetime(2026, 10, 4, 17, 0, tzinfo=datetime.UTC)


@pytest.fixture
def make_dk() -> type[_FakeDK]:
    """``make_dk(**options)``: a DraftKings edge stub."""
    return _FakeDK


@pytest.fixture
def make_contest_db() -> type[_FakeContestDB]:
    """``make_contest_db(**options)``: an in-memory ContestDatabase edge stub."""
    return _FakeContestDB


@pytest.fixture
def make_sources(tmp_path: Path) -> Callable[..., SnapshotSources]:
    """``make_sources(dk, contest_db, vips=..., now=...)``: sources with the salary dir under ``tmp_path``."""

    def build(
        dk: SnapshotDkPort,
        contest_db: SnapshotContestDbPort | None,
        *,
        vips: Iterable[str] = (),
        now: datetime.datetime = SNAPSHOT_NOW,
    ) -> SnapshotSources:
        return SnapshotSources(dk=dk, contest_db=contest_db, now=lambda: now, salary_dir=tmp_path, vips=list(vips))

    return build


@pytest.fixture
def salary_row() -> Callable[..., list[str]]:
    def build(
        name: str, team: str, game_info: str, draftable_id: str | None, *, pos: str = "QB", salary: int = 8000
    ) -> list[str]:
        """A salary CSV row (``SALARY_HEADER`` columns); the roster position is the position."""
        return [pos, name, draftable_id or "", pos, str(salary), game_info, team]

    return build


@pytest.fixture
def by_name() -> Callable[[list[dict]], dict[str, dict]]:
    def index(rows: list[dict]) -> dict[str, dict]:
        return {row["name"]: row for row in rows}

    return index
