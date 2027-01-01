"""Fixtures for the snapshot_v3 collector tests: edge stubs, sources and salary-row builders.

Tests hand the edge stubs to ``collect_snapshot`` in ``SnapshotSources``; the CSV headers are what
``_FakeDK`` serves its rows under. Collector tests that subclass ``_FakeDK`` at module scope, and the
golden scenario modules (``scenario_*.py``) that build ``_FakeContestDB`` outside pytest, cannot reach
a fixture and import the class from this module.
"""

import csv
import datetime
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any

import pytest

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from dk_results.services.snapshot_v3.ports import SnapshotContestDbPort, SnapshotDkPort, SnapshotSources

# Sunday 2026-10-04, 13:00 in New York: the collector names the salary file DKSalaries_<SPORT>_Sunday.csv.
SNAPSHOT_NOW = datetime.datetime(2026, 10, 4, 17, 0, tzinfo=datetime.UTC)

SALARY_HEADER = ["Position", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"]
STANDINGS_HEADER = [
    "Rank",
    "EntryId",
    "EntryName",
    "TimeRemaining",
    "Points",
    "Lineup",
    "",
    "Player",
    "Pos",
    "%",
    "FPTS",
]


def _pool_row(name: str, game_status: str) -> dict[str, Any]:
    return {
        "name": name,
        "player_key": f"nba:{name.lower()}",
        "position": "PG",
        "roster_positions": ["PG"],
        "salary": 9000,
        "team": "AAA",
        "game_status": game_status,
        "ownership_pct": 10.0,
        "fantasy_points": 0.0,
        "value": 0.0,
    }


def live_bundle(**overrides: Any) -> SourceBundle:
    """A live NBA contest 900 with one player in progress and one pre-game; ``overrides`` replace fields."""
    bundle = SourceBundle(
        sport="nba",
        draftkings_sport="NBA",
        contest_id="900",
        name="NBA Contest",
        state="live",
        start_time="2026-10-04T00:00:00Z",
        entry_fee_cents=1000,
        prize_pool_cents=100000,
        max_entries=100,
        max_entries_per_user=1,
        selection_reason={"mode": "explicit_id", "criteria": {"contest_id": "900"}},
        players=[_pool_row("A", "In Progress"), _pool_row("B", "LAL@BOS 07:30PM ET")],
    )
    return replace(bundle, **overrides)


class _FakeDK:
    """DraftKings edge stub: no network, records the salary path it was handed and the VIP entries it served.

    Serves a salary CSV of ``salary_rows`` (``SALARY_HEADER`` columns), standings CSV rows and, for VIP
    lineups, the Scorecards of each entry key in ``scorecards``.
    """

    def __init__(
        self,
        *,
        detail=None,
        leaderboard=None,
        standings_rows=None,
        scorecards: Mapping[str, list[dict]] = MappingProxyType({}),
        draftables=None,
        draftables_error=None,
        salary_rows: Sequence[list[str]] = (),
    ):
        self._detail = detail or {}
        self._leaderboard = leaderboard if leaderboard is not None else {}
        self.standings_rows = standings_rows if standings_rows is not None else [["header"], ["row"]]
        self._scorecards = scorecards
        self.salary_path = None
        self._draftables = draftables if draftables is not None else {"draftables": [], "competitions": []}
        self._draftables_error = draftables_error
        self.draftables_requests: list[int] = []
        self.salary_rows = list(salary_rows)
        self.entry_requests: list[str] = []

    def get_contest_detail(self, _contest_id):
        return self._detail

    def get_leaderboard(self, contest_id, *, timeout=None):
        return self._leaderboard

    def download_salary_csv(self, sport, draft_group, filename, /):
        with open(filename, "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([SALARY_HEADER, *self.salary_rows])
        self.salary_path = filename

    def download_contest_rows(self, contest_id, /, *, timeout=30, contest_dir=None):
        return self.standings_rows

    def get_entry(self, draft_group, entry_key, *, timeout=None, session=None):
        self.entry_requests.append(entry_key)
        if entry_key not in self._scorecards:
            raise AssertionError(f"this fake serves no VIP entry {entry_key!r}; pass its scorecards")
        return {"entries": [{"roster": {"scorecards": self._scorecards[entry_key]}}]}

    def clone_auth_to(self, target_session):
        return None

    def get_draftables(self, draft_group, timeout=None):
        self.draftables_requests.append(draft_group)
        if self._draftables_error is not None:
            raise self._draftables_error
        return self._draftables


class _FakeContestDB:
    """In-memory ContestDatabase edge stub serving the snapshot contest DB port: one full row and the candidates."""

    def __init__(
        self, *, by_id: ContestRow | None = None, candidates: list[LiveContestCandidate] | None = None
    ) -> None:
        self._by_id = by_id
        self._candidates = list(candidates or [])
        self.closed = False

    def get_live_contest_candidates(self, _name, entry_fee=None, keyword=None, limit=None, now=None):
        return self._candidates

    def get_contest_by_id(self, _contest_id):
        return self._by_id

    def close(self):
        self.closed = True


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
        return SnapshotSources(dk=dk, contest_db=contest_db, now=now, salary_dir=tmp_path, vips=tuple(vips))

    return build


@pytest.fixture
def salary_row() -> Callable[..., list[str]]:
    def build(
        name: str,
        team: str,
        game_info: str,
        draftable_id: str | None,
        *,
        pos: str = "QB",
        salary: int = 8000,
        roster: str | None = None,
    ) -> list[str]:
        """A salary CSV row (``SALARY_HEADER`` columns); the roster position defaults to the position."""
        return [pos, name, draftable_id or "", roster or pos, str(salary), game_info, team]

    return build


_GOLF_CONTEST = ContestRow(
    dk_id=321,
    name="PGA $20 Double Up",
    draft_group=8,
    positions_paid=1,
    start_date="2026-10-04T08:00:00",
    entry_fee=25,
    entries=2,
    contest_state="LIVE",
    prize_pool=40,
)


@pytest.fixture
def make_golf_sources(make_dk, make_contest_db, make_sources, salary_row) -> Callable[..., SnapshotSources]:
    """``make_golf_sources(names, live_golf=...)``: sources serving golf contest 321 with a pool of ``names``."""

    def build(names: list[str], *, live_golf: LiveGolfSource | None) -> SnapshotSources:
        dk = make_dk(
            salary_rows=[
                salary_row(name, "", "Masters Tournament", str(100 + index), pos="G")
                for index, name in enumerate(names)
            ]
        )
        return replace(make_sources(dk, make_contest_db(by_id=_GOLF_CONTEST)), live_golf=live_golf)

    return build


@pytest.fixture
def collect_golf(make_golf_sources) -> Callable[..., SourceBundle]:
    """``collect_golf(names, live_golf=...)``: the collected bundle of a golf pool of ``names``."""

    def collect(names: list[str], *, live_golf: LiveGolfSource | None, sport: str = "GOLF") -> SourceBundle:
        sources = make_golf_sources(names, live_golf=live_golf)
        return collect_snapshot(sport=sport, contest_id=321, sources=sources)

    return collect


@pytest.fixture
def by_name() -> Callable[[Sequence[dict]], dict[str, dict]]:
    def index(rows: Sequence[dict]) -> dict[str, dict]:
        return {row["name"]: row for row in rows}

    return index
