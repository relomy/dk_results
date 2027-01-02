import datetime
import os
import pickle
import sqlite3
import sys
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any, ClassVar
from unittest import mock
from zoneinfo import ZoneInfo

import dotenv
import pytest
import requests

from dk_results import config, run_marker
from dk_results.contest_fetch import FetchedContest, fetch_contest
from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import NFLSport, Sport
from dk_results.domain.user import User
from dk_results.draftkings.cookies import CookieStore
from dk_results.persistence.contestdatabase import ContestRow
from dk_results.sheets.no_sheet import NoSheet
from dk_results.sport_processor import (
    SportProcessor,
    SportProcessorConfig,
)
from tests import clock_lock


def pytest_configure(config: pytest.Config) -> None:
    """Lock the clock seam for the whole session (see ``tests/clock_lock.py``)."""
    clock_lock.install()


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"

for path in (REPO_ROOT, SRC_ROOT):
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)


@pytest.fixture(autouse=True)
def _isolated_environment(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The checkout's ``.env`` is never loaded, and ``os.environ`` is restored after each test."""

    def load_dotenv(dotenv_path: Path, **kwargs: Any) -> bool:
        return dotenv_path != REPO_ROOT / ".env" and dotenv.load_dotenv(dotenv_path, **kwargs)

    monkeypatch.setattr(config, "load_dotenv", load_dotenv)
    with mock.patch.dict(os.environ):
        yield


@pytest.fixture(autouse=True)
def marker_dir(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Success markers go to a temp directory: a test must never refresh a real one."""
    path = tmp_path_factory.mktemp("markers")
    monkeypatch.setattr(run_marker, "MARKER_DIR", path)
    return path


class _StubLobbyResponse:
    """Stand-in for a requests.Response carrying a fixed JSON payload."""

    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


@pytest.fixture
def anonymous_lobby(monkeypatch):
    """Exercise the real DraftKings client on an unauthenticated lobby read.

    Trips (AssertionError) if the path constructs ``AuthSession`` or a
    ``CookieStore`` — cookie loading (once yt-dlp extraction) regressed
    ``dkcontests.py`` latency (ADR-0009, #102). Returns a ``serve(payload)``
    callable that stubs ``Session.get`` so no network I/O happens; the real
    ``DraftKings.__init__`` / session construction still runs.
    """
    from dk_results.draftkings import client as dk_client_module
    from dk_results.draftkings import session as dk_session_module

    def _forbid(name):
        def _boom(*_args, **_kwargs):
            raise AssertionError(f"lobby reads must not reach {name} (ADR-0009)")

        return _boom

    monkeypatch.setattr(dk_client_module, "AuthSession", _forbid("AuthSession"))
    monkeypatch.setattr(dk_session_module, "CookieStore", _forbid("CookieStore"))

    def serve(payload):
        monkeypatch.setattr(
            "requests.sessions.Session.get",
            lambda self, *args, **kwargs: _StubLobbyResponse(payload),
        )

    return serve


# ── Contest entrant pages ────────────────────────────────────────────────────


class _FakeEntrants:
    """A ContestResultsPort serving entrant pages: ``contests`` maps an id to its pages.

    A tuple is a page listing those names, a string is served as it is and an exception is raised.
    Every page read takes ``seconds`` on the clock ``elapsed`` counts.
    """

    def __init__(self, contests: dict[int, list] | None = None, *, seconds: float = 0) -> None:
        self.contests = contests or {}
        self.seconds = seconds
        self.elapsed = 0.0
        self.calls: list[tuple[int, int]] = []

    def get_contest_entrants_page(self, contest_id, page_no, timeout=None, session=None) -> str:
        self.elapsed += self.seconds
        self.calls.append((contest_id, page_no))
        pages = self.contests.get(contest_id, [])
        page = pages[page_no - 1] if page_no <= len(pages) else ""
        if isinstance(page, Exception):
            raise page
        if isinstance(page, tuple):
            return "".join(f'<div data-un="{name}"></div>' for name in page)
        return page

    def get_contest_detail(self, dk_id, timeout=None):
        return {"contestDetail": {"contestStateDetail": "UPCOMING"}}

    def get_leaderboard(self, contest_id, timeout=None, session=None):
        return {}

    def read(self) -> list[int]:
        """The contests read, in order, once each."""
        return list(dict.fromkeys(dk_id for dk_id, _page_no in self.calls))


@pytest.fixture
def make_entrants() -> type[_FakeEntrants]:
    return _FakeEntrants


# ── db_main: edge fakes, their variants and SportProcessor builders ──────────


def _salary_csv_text() -> str:
    return (
        "Position,ID,Name,ID2,Roster Position,Salary,Game Info,TeamAbbrev,AvgPoints\n"
        "QB,,Tom Brady,,QB,7000,NE@NYJ 1:00PM ET,NE,0\n"
        "RB,,Derrick Henry,,RB/FLEX,8000,TEN@IND 1:00PM ET,TEN,0\n"
    )


def _standings_rows() -> list[list[str]]:
    return [
        [
            "Rank",
            "EntryId",
            "EntryName",
            "TimeRemaining",
            "Points",
            "Lineup",
            "",
            "Player",
            "Roster Position",
            "%Drafted",
            "FPTS",
        ],
        [
            "1",
            "111",
            "UserA",
            "0",
            "120",
            "QB Tom Brady RB Derrick Henry",
            "",
            "",
            "",
            "",
            "",
        ],
        ["", "", "", "", "", "", "", "Tom Brady", "QB", "50.00%", "20"],
        ["", "", "", "", "", "", "", "", "", "", ""],
    ]


def _standings_rows_with_missing_vip_entry() -> list[list[str]]:
    return [
        [
            "Rank",
            "EntryId",
            "EntryName",
            "TimeRemaining",
            "Points",
            "Lineup",
            "",
            "Player",
            "Roster Position",
            "%Drafted",
            "FPTS",
        ],
        [
            "1",
            "111",
            "UserA",
            "0",
            "120",
            "QB Tom Brady RB Derrick Henry",
            "",
            "",
            "",
            "",
            "",
        ],
        [
            "2",
            "",
            "UserB",
            "0",
            "110",
            "QB Tom Brady RB Derrick Henry",
            "",
            "",
            "",
            "",
            "",
        ],
        ["", "", "", "", "", "", "", "Tom Brady", "QB", "50.00%", "20"],
    ]


class _FakeContestDb:
    """The writer's contest DB: it keeps the cash status it is asked to persist; bonus state goes to ``conn``."""

    def __init__(self):
        self.cash_lines: dict[int, tuple[int | None, float | None]] = {}
        self.vip_statuses: dict[int, list] = {}
        self.conn = sqlite3.connect(":memory:")

    def persist_standings_cash_snapshot(self, dk_id, rank, points, statuses):
        self.cash_lines[dk_id] = (rank, points)
        self.vip_statuses[dk_id] = statuses


class _FakeDraftKings:
    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        path = Path(filename)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(_salary_csv_text(), encoding="utf-8")

    def download_contest_rows(self, *_args, **_kwargs):
        return _standings_rows()

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        raise NotImplementedError

    def get_entry(
        self,
        draft_group: int,
        entry_key: str,
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        raise NotImplementedError

    def clone_auth_to(self, target_session: requests.Session) -> None:
        pass

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        raise AssertionError("single requests only")


class _FakeDraftKingsWithEntries(_FakeDraftKings):
    """Serves UserA's entry (key "111"): Derrick Henry at RB with a 100-yard rushing bonus."""

    def __init__(self) -> None:
        self.entry_requests: list[tuple[int, str]] = []

    def get_entry(self, draft_group, entry_key, *, timeout=None, session=None):
        self.entry_requests.append((draft_group, entry_key))
        scorecard = {
            "displayName": "Derrick Henry",
            "rosterPosition": "RB",
            "score": "24.5",
            "statsDescription": "1 RUSH TD, 100YdRush",
            "projection": {},
        }
        return {"entries": [{"roster": {"scorecards": [scorecard]}}]}


class _FakeDraftKingsNoStandings(_FakeDraftKings):
    def download_contest_rows(self, *_args, **_kwargs):
        return None


class _FakeDraftKingsTrackVipEntries(_FakeDraftKings):
    captured_vip_entries: ClassVar[dict] = {}

    def download_contest_rows(self, *_args, **_kwargs):
        return _standings_rows_with_missing_vip_entry()


class _FakeDraftKingsTiedAtTop(_FakeDraftKings):
    def download_contest_rows(self, *_args, **_kwargs):
        both = "QB Tom Brady RB Derrick Henry"
        return [
            ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"],
            ["1", "111", "UserA", "0", "120", both],
            ["2", "222", "UserB", "0", "120", both],
            ["3", "333", "UserC", "30", "100", "RB Derrick Henry"],
        ]


class _FakeSheet(NoSheet):
    def __init__(self):
        self.players = []

    def write_players(self, values, format_plan=()):
        self.players = list(values)

    def write_vip_lineups(self, lineups, /):
        return True  # stands in for a sport with a tab


class _CapturingSheet(_FakeSheet):
    def __init__(self):
        super().__init__()
        self.non_cashing_info = None

    def add_non_cashing_info(self, info):
        self.non_cashing_info = info


def _build_processor(
    db, vips, *, sheet=None, nolineups: bool = False, bonus_sender=None, sheet_factory=None, **extra
) -> SportProcessor:
    if sheet is None:
        sheet = _FakeSheet()
    return SportProcessor(
        contest_db=db,
        sheet_factory=sheet_factory or (lambda _sport: sheet),
        bonus_sender=bonus_sender,
        config=SportProcessorConfig(write_optimal_lineup=nolineups),
        now=datetime.datetime(2026, 2, 14, 12, 0, 0),
        vips=vips,
        **extra,
    )


# 2026-02-14 is a Saturday in New York: the salary file is DKSalaries_<SPORT>_Saturday.csv.
FETCH_NOW = datetime.datetime(2026, 2, 14, 12, 0, tzinfo=ZoneInfo("America/New_York"))


def _contest_row(**overrides: Any) -> ContestRow:
    """The default live contest: 123, one position paid, a draft group."""
    fields: dict[str, Any] = {
        "dk_id": 123,
        "name": "Test Contest",
        "draft_group": 999,
        "positions_paid": 1,
        "start_date": "2026-02-14 01:00:00",
        "entry_fee": 25,
        "entries": 100,
    }
    return ContestRow(**{**fields, **overrides})


@pytest.fixture
def salary_csv_text() -> str:
    return _salary_csv_text()


@pytest.fixture
def live_contest_db() -> _FakeContestDb:
    return _FakeContestDb()


@pytest.fixture
def make_contest_row() -> Callable[..., ContestRow]:
    """``make_contest_row(**overrides)``: contest 123 (one position paid, a draft group) with fields replaced."""
    return _contest_row


@pytest.fixture
def fake_dk() -> _FakeDraftKings:
    """DraftKings serving UserA's standings and the salary file; its VIP entry reads fail."""
    return _FakeDraftKings()


@pytest.fixture
def dk_with_vip_entries() -> _FakeDraftKingsWithEntries:
    return _FakeDraftKingsWithEntries()


@pytest.fixture
def dk_no_standings() -> _FakeDraftKingsNoStandings:
    return _FakeDraftKingsNoStandings()


@pytest.fixture
def dk_track_vip_entries() -> _FakeDraftKingsTrackVipEntries:
    """Standings where VIP UserB has no entry key, so fetching UserB's lineup reads the (failing) leaderboard."""
    return _FakeDraftKingsTrackVipEntries()


@pytest.fixture
def dk_tied_at_top() -> _FakeDraftKingsTiedAtTop:
    return _FakeDraftKingsTiedAtTop()


@pytest.fixture
def fake_sheet() -> _FakeSheet:
    return _FakeSheet()


@pytest.fixture
def capturing_sheet() -> _CapturingSheet:
    return _CapturingSheet()


@pytest.fixture
def make_sport_processor() -> Callable[..., SportProcessor]:
    """``make_sport_processor(db, vips, sheet=..., nolineups=..., bonus_sender=..., sheet_factory=..., **extra)``."""
    return _build_processor


@pytest.fixture
def make_fetched(tmp_path: Path) -> Callable[..., FetchedContest]:
    """``make_fetched(sport=NFLSport, contest=None, dk=None, vips=())``: ``fetch_contest`` over the fake DraftKings."""

    def fetch(
        sport: type[Sport] = NFLSport,
        contest: ContestRow | None = None,
        dk: Any = None,
        vips: tuple[str, ...] = (),
    ) -> FetchedContest:
        return fetch_contest(
            sport,
            contest or _contest_row(),
            dk=dk or _FakeDraftKings(),
            salary_dir=tmp_path,
            now=FETCH_NOW,
            vips=vips,
        )

    return fetch


@pytest.fixture
def showdown_slot_listings() -> SlotListings:
    """NBA Showdown listings of "Player A": Captain draftable "100" at 9000, UTIL draftable "200" at 6000."""
    return SlotListings.from_players(
        Player("Player A", "F", slot, salary, "SAS@BOS", "SAS", draftable_id=draftable_id)
        for slot, draftable_id, salary in (("CPT", "100", 9000), ("UTIL", "200", 6000))
    )


@pytest.fixture
def make_standings() -> Callable[..., ContestStandings]:
    def build(*, users: list[User] | None = None) -> ContestStandings:
        return ContestStandings(
            players={},
            users=users or [],
            vip_list=[],
            positions_paid=None,
            min_rank=0,
            min_cash_pts=0.0,
            non_cashing_users=0,
            non_cashing_avg_pmr=0.0,
            non_cashing_players={},
        )

    return build


DK_COOKIE = {"name": "a", "value": "b", "domain": ".draftkings.com", "path": "/", "expires": None, "secure": True}
# 2026-12-12 20:36 EST, the Pi run that blocked on yt-dlp (#399).
COOKIE_NOW = datetime.datetime(2026, 12, 12, 20, 36, tzinfo=ZoneInfo("America/New_York"))


class RecordingExport:
    """A CookieStore.export fake that records each call and returns DK_COOKIE."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> list[dict[str, Any]]:
        self.calls += 1
        return [DK_COOKIE]


@pytest.fixture
def make_cookie_store(tmp_path: Path) -> Callable[..., CookieStore]:
    """Build a CookieStore over tmp_path at COOKIE_NOW; ``age_hours=None`` leaves no pickle."""

    def build(age_hours: float | None, **overrides: Any) -> CookieStore:
        path = tmp_path / "dk_auth_cookies.pkl"
        if age_hours is not None:
            path.write_bytes(pickle.dumps([DK_COOKIE]))
            mtime = COOKIE_NOW.timestamp() - age_hours * 3600
            os.utime(path, (mtime, mtime))
        overrides.setdefault("export", RecordingExport())
        return CookieStore(filename=str(path), now=lambda: COOKIE_NOW, **overrides)

    return build
