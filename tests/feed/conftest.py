"""Shared fakes and builders for the feed's tests: recording and replay, and ``results/recent.json``."""

from __future__ import annotations

import datetime
import json
import pickle
from collections import Counter
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
import requests
from persistence.builders import insert_contest

from dk_results import contest_fetch
from dk_results.domain.contest import Contest
from dk_results.feed.dk_recording import RecordedCall
from dk_results.feed.live_selection import build_live_snapshot
from dk_results.feed.recent_results import RECENT_KEY, standings_path
from dk_results.feed.record_run import RunInputs, contest_rows_for, record_live_snapshot
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.services.json_stable import to_stable_json
from dk_results.services.snapshot_v3.ports import SnapshotDkPort, SnapshotSources
from dk_results.sport_processor import SportProcessor, SportProcessorConfig
from tests.clock_lock import fixed_clock, local_tz
from tests.feed.replay_dk import ReplayDraftKings
from tests.services.scenario_nfl_mid_slate import (
    NFL_MID_SLATE_NOW,
    NFL_MID_SLATE_STANDINGS_LIMIT,
    NFL_MID_SLATE_VIPS,
    nfl_mid_slate_dk,
)

STAMP = "<generated_at>"
# The contest the NFL mid-slate scenario selects, as its ``contests`` row.
_NFL_MID_SLATE_CONTEST = {
    "dk_id": 300400,
    "sport": "NFL",
    "name": "NFL $50 Double Up [Single Entry]",
    "start_date": "2026-10-04 13:00:00",
    "draft_group": 154300,
    "total_prizes": 1000,
    "entries": 20,
    "positions_paid": 10,
    "entry_fee": 50,
    "entry_count": 0,
    "max_entry_count": 1,
    "completed": 0,
    "status": "LIVE",
    "completed_at": None,
    "cash_line_rank": None,
    "cash_line_points": None,
}
# ``update_contest`` stamps ``completed_at`` from ``now`` only on a COMPLETED status; a row without a stamp gets none.
_UNSTAMPED = datetime.datetime(2000, 1, 1, tzinfo=datetime.UTC)


class CountingDraftKings(ReplayDraftKings):
    """The replay port, keeping each call as (method, positional args); ``no_standings`` ids download no standings."""

    def __init__(self, calls: list[RecordedCall]) -> None:
        super().__init__(calls)
        self.made: list[tuple[str, tuple[Any, ...]]] = []
        self.no_standings: set[int] = set()

    @property
    def counts(self) -> Counter[str]:
        """How often each method was called."""
        return Counter(method for method, _args in self.made)

    def downloads_of(self, method: str) -> Counter[tuple[Any, ...]]:
        """How often each positional-argument tuple was passed to ``method``."""
        return Counter(args for name, args in self.made if name == method)

    def get_contest_detail(self, dk_id: int) -> dict[str, Any]:
        self.made.append(("get_contest_detail", (dk_id,)))
        return super().get_contest_detail(dk_id)

    def get_draftables(self, draft_group: int, timeout: int | None = None) -> dict[str, Any]:
        self.made.append(("get_draftables", (draft_group,)))
        return super().get_draftables(draft_group, timeout)

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        self.made.append(("get_leaderboard", (contest_id,)))
        return super().get_leaderboard(contest_id, timeout=timeout)

    def get_entry(
        self,
        draft_group: int,
        entry_key: str,
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        self.made.append(("get_entry", (draft_group, entry_key)))
        return super().get_entry(draft_group, entry_key, timeout=timeout, session=session)

    def clone_auth_to(self, target_session: requests.Session) -> None:
        self.made.append(("clone_auth_to", ()))
        super().clone_auth_to(target_session)

    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        self.made.append(("download_salary_csv", (sport, draft_group)))
        super().download_salary_csv(sport, draft_group, filename)

    def download_contest_rows(self, contest_id: int, **kwargs: Any) -> list[list[str]] | None:
        self.made.append(("download_contest_rows", (contest_id,)))
        if contest_id in self.no_standings:
            return None
        return super().download_contest_rows(contest_id, **kwargs)


_PARSED: dict[Any, Any] = {}


@pytest.fixture(autouse=True)
def parse_each_recorded_standings_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """Parse each distinct input once per session; every caller gets its own unpickled copy."""
    parse = contest_fetch.parse_contest_standings

    def cached(sport: Any, salary_rows: Any, standings_rows: Any, positions_paid: Any = None, vips: Any = None) -> Any:
        salary, standings = list(salary_rows), list(standings_rows)
        key = (sport, tuple(map(tuple, salary)), tuple(map(tuple, standings)), positions_paid, tuple(vips or ()))
        if key not in _PARSED:
            parsed = parse(sport, salary, standings, positions_paid=positions_paid, vips=vips)
            _PARSED[key] = pickle.dumps(parsed, pickle.HIGHEST_PROTOCOL)
        return pickle.loads(_PARSED[key])

    monkeypatch.setattr(contest_fetch, "parse_contest_standings", cached)


@pytest.fixture(autouse=True)
def eastern_local_time() -> Iterator[None]:
    """Run at the Pi's local time, Eastern: the recorded contests' ``start_date`` is naive local time there."""
    with local_tz("America/New_York"):
        yield


class _Missing:
    def __repr__(self) -> str:
        return "<missing>"


_MISSING = _Missing()


class FakeSender:
    """A Discord sender that keeps its messages instead of posting them."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def send_message(self, message: str) -> None:
        self.messages.append(message)


def _lobby_contest(row: dict[str, Any]) -> Contest:
    """``row`` as the DraftKings lobby row ``insert_contests`` stores it from."""
    start_ms = round(datetime.datetime.fromisoformat(row["start_date"]).timestamp() * 1000)
    lobby = {
        "id": row["dk_id"],
        "sd": f"/Date({start_ms})/",
        "n": row["name"],
        "dg": row["draft_group"],
        "po": row["total_prizes"],
        "m": row["entries"],
        "a": row["entry_fee"],
        "ec": row["entry_count"],
        "mec": row["max_entry_count"],
        "gameType": "Classic",
        "gameTypeId": 1,
        "attr": {},
    }
    return Contest.from_lobby(lobby, row["sport"])


def _seed_contest_db(path: Path, rows: list[dict[str, Any]]) -> ContestDatabase:
    db = ContestDatabase(str(path))
    db.ensure_schema()
    db.insert_contests([_lobby_contest(row) for row in rows])
    for row in rows:
        stamp = row["completed_at"]
        db.update_contest(
            row["dk_id"],
            positions_paid=row["positions_paid"],
            status=row["status"],
            completed=row["completed"],
            now=datetime.datetime.fromisoformat(stamp) if stamp else _UNSTAMPED,
        )
        if row["cash_line_rank"] is not None or row["cash_line_points"] is not None:
            db.persist_standings_cash_snapshot(row["dk_id"], row["cash_line_rank"], row["cash_line_points"], [])
    return db


def _stamped_timestamps_normalized(payload: dict[str, Any]) -> Any:
    """``payload`` as plain JSON, with each timestamp the feed stamps from its own clock replaced by ``STAMP``.

    Those are exactly: the envelope's ``generated_at`` and ``snapshot_at``; and in each sport payload,
    ``updated_at``, ``primary_contest.selected_at``, and each contest's ``live_metrics.updated_at`` and
    ``metrics.updated_at``. No other field is touched, even one holding the same value.
    """
    plain = json.loads(to_stable_json(payload))
    stamped: list[tuple[dict[str, Any], str]] = [(plain, "generated_at"), (plain, "snapshot_at")]
    for sport in plain.get("sports", {}).values():
        stamped += [(sport, "updated_at"), (sport.get("primary_contest", {}), "selected_at")]
        for contest in sport.get("contests", []):
            stamped += [(contest.get("live_metrics", {}), "updated_at"), (contest.get("metrics", {}), "updated_at")]
    for holder, name in stamped:
        if name in holder:
            holder[name] = STAMP
    return plain


def _children(left: Any, right: Any, path: str) -> list[tuple[Any, Any, str]] | None:
    """The paired children of two dicts, or of two lists of one length; None for anything else."""
    if isinstance(left, dict) and isinstance(right, dict):
        return [(left.get(k, _MISSING), right.get(k, _MISSING), f"{path}.{k}") for k in sorted(set(left) | set(right))]
    if isinstance(left, list) and isinstance(right, list) and len(left) == len(right):
        return [(a, b, f"{path}[{i}]") for i, (a, b) in enumerate(zip(left, right, strict=True))]
    return None


def _differences(left: Any, right: Any, path: str = "$") -> list[str]:
    """Each JSON path where ``left`` and ``right`` differ, as ``<path>: <left> != <right>``."""
    children = _children(left, right, path)
    if children is None:
        return [] if left == right else [f"{path}: {left!r} != {right!r}"]
    return [difference for child in children for difference in _differences(*child)]


@pytest.fixture
def payload_differences() -> Callable[[Any, Any], list[str]]:
    """``payload_differences(replayed, recorded)``: the JSON paths where two payloads differ."""
    return _differences


@pytest.fixture
def fake_sender() -> FakeSender:
    return FakeSender()


@pytest.fixture
def seed_contest_db() -> Callable[[Path, list[dict[str, Any]]], ContestDatabase]:
    """``seed_contest_db(path, rows)``: a contest DB at ``path`` holding exactly the recorded ``contests`` rows."""
    return _seed_contest_db


@pytest.fixture
def stamped_timestamps_normalized() -> Callable[[dict[str, Any]], Any]:
    return _stamped_timestamps_normalized


@pytest.fixture
def recorded_run_dir() -> Path:
    """The committed recording the replay test pins (``docs/TESTING.md``, "Recording a feed run")."""
    return Path(__file__).parent / "recorded_run"


@pytest.fixture
def record_synthetic_scenario(
    tmp_path_factory: pytest.TempPathFactory, fake_sheet: Any, fake_sender: FakeSender
) -> Callable[[Path], dict[str, Any] | None]:
    """``record(out_dir)``: the NFL mid-slate golden scenario run through ``record_live_snapshot``.

    DraftKings is the scenario's stub, the contest DB a temp file seeded with its contest, the clock and
    VIPs the scenario's; sheets and Discord are fakes. Each call records a fresh run into ``out_dir``.
    """

    def record(out_dir: Path) -> dict[str, Any] | None:
        scratch = tmp_path_factory.mktemp("synthetic_run")
        db = _seed_contest_db(scratch / "contests.db", [_NFL_MID_SLATE_CONTEST])

        def build(dk: SnapshotDkPort) -> dict[str, Any] | None:
            processor = SportProcessor(
                contest_db=db,
                sheet_factory=lambda _sport: fake_sheet,
                bonus_sender=fake_sender,
                config=SportProcessorConfig(),
                now=NFL_MID_SLATE_NOW.astimezone(ZoneInfo("America/New_York")),
                vips=list(NFL_MID_SLATE_VIPS),
            )

            @contextmanager
            def open_sources() -> Generator[SnapshotSources]:
                yield SnapshotSources(
                    dk=dk, contest_db=db, now=NFL_MID_SLATE_NOW, salary_dir=scratch, vips=NFL_MID_SLATE_VIPS
                )

            return build_live_snapshot(
                ["NFL"],
                standings_limit=NFL_MID_SLATE_STANDINGS_LIMIT,
                processor=processor,
                contest_db=db,
                now=NFL_MID_SLATE_NOW,
                open_sources=open_sources,
            )

        inputs = RunInputs(
            sports=["NFL"],
            standings_limit=NFL_MID_SLATE_STANDINGS_LIMIT,
            producer_commit=None,
            clock=NFL_MID_SLATE_NOW,
            vips=list(NFL_MID_SLATE_VIPS),
            contests=contest_rows_for(db, ["NFL"]),
        )
        with fixed_clock(NFL_MID_SLATE_NOW):  # the envelope's `generated_at` reads the clock
            return record_live_snapshot(nfl_mid_slate_dk(), build, inputs=inputs, out_dir=out_dir)

    return record


# ── results/recent.json ──────────────────────────────────────────────────────

NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)
HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"]


class FakeStore:
    def __init__(self, recent: dict[str, Any] | None = None) -> None:
        self.objects: dict[str, dict[str, Any]] = {} if recent is None else {RECENT_KEY: recent}
        self.puts: list[str] = []

    def get_json(self, key: str) -> dict[str, Any] | None:
        value = self.objects.get(key)
        return None if value is None else json.loads(json.dumps(value))

    def put_json(self, key: str, body: dict[str, Any], content_type: str = "application/json") -> None:
        self.objects[key] = json.loads(json.dumps(body))
        self.puts.append(key)


class FakeDk:
    def __init__(self, rows: dict[int, list[list[str]]] | None = None) -> None:
        self.rows = rows or {}
        self.calls: list[tuple[str, int]] = []
        self.failing: set[int] = set()

    def download_contest_rows(
        self,
        contest_id: int,
        /,
        *,
        timeout: int = 30,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None:
        self.calls.append(("rows", contest_id))
        if contest_id in self.failing:
            raise RuntimeError("DraftKings down")
        return self.rows.get(contest_id)

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        raise AssertionError("results do not request payouts")

    # The rest of ``ContestFetchPort``: results never read the salary file or an entry's lineup.
    def download_salary_csv(self, sport: str, draft_group: int, filename: str, /) -> None:
        raise AssertionError("results do not download salaries")

    def get_entry(
        self, draft_group: int, entry_key: str, *, timeout: int | None = None, session: requests.Session | None = None
    ) -> dict[str, Any]:
        raise AssertionError("results do not read lineups")

    def clone_auth_to(self, target_session: requests.Session) -> None:
        raise AssertionError("results do not clone the session")

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        raise AssertionError("single requests only")


def standings(count: int, *, remaining: str = "0", tie_at: int | None = None) -> list[list[str]]:
    """A standings CSV: ``count`` entries ranked 1..count with falling points (or all tied at rank ``tie_at``)."""
    rows = [HEADER]
    for index in range(1, count + 1):
        rank = tie_at if tie_at is not None and index >= tie_at else index
        rows.append([str(rank), f"e{index}", f"user{index}", remaining, str(1000 - index), "NBA lineup"])
    rows.append(["", "", "", "", "", "", "Player", "10%"])
    return rows


def save(contest_dir: Path, dk_id: int, rows: list[list[str]]) -> None:
    contest_dir.mkdir(exist_ok=True)
    standings_path(contest_dir, dk_id).write_text("\n".join(",".join(row) for row in rows), encoding="utf-8")


@pytest.fixture
def db() -> Iterator[ContestDatabase]:
    database = ContestDatabase(":memory:")
    database.ensure_schema()
    yield database
    database.close()


def add_completed(
    db: ContestDatabase,
    dk_id: int,
    *,
    completed_at: str = "2026-12-13T05:00:00Z",
    name: str = "NBA $25 Double Up",
    sport: str = "NBA",
    positions_paid: int | None = 5,
    total_prizes: int = 250,
    draft_group: int | None = None,
    start_date: str | None = None,
) -> None:
    """A COMPLETED contest; unless ``start_date`` says otherwise it started the evening before ``completed_at``."""
    if start_date is None:
        completed = datetime.datetime.fromisoformat(completed_at)
        start_date = f"{completed.date() - datetime.timedelta(days=1):%Y-%m-%d} 19:00:00"
    insert_contest(
        db,
        dk_id=dk_id,
        sport=sport,
        name=name,
        start_date=start_date,
        draft_group=draft_group or dk_id,
        total_prizes=total_prizes,
        entries=10,
        positions_paid=positions_paid,
        entry_fee=25,
        completed=1,
        status="COMPLETED",
    )
    db.conn.execute("UPDATE contests SET completed_at=? WHERE dk_id=?", (completed_at, dk_id))
    db.conn.commit()
