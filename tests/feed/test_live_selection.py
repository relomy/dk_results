"""Live selection: which sports are live, idle, completed-in-window or failed, and what gets fetched for each."""

import datetime
import logging
import sqlite3
from contextlib import contextmanager

import pytest

from dk_results.contest_fetch import FetchedContest, StandingsUnavailableError, StandsParseError
from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.sport import NFLSport, Sport, get_sport_choices
from dk_results.feed import live_selection
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.services.snapshot_v3.ports import SnapshotSources
from tests.clock_lock import fixed_clock

_NOW = datetime.datetime(2026, 10, 10, 12, 0, tzinfo=datetime.UTC)
_CHOICES = get_sport_choices()
_SELECTION = "dk_results.feed.live_selection"


def _db(*contests: tuple[str, int, str]) -> ContestDatabase:
    """A contest DB holding ``(sport, dk_id, "LIVE" | "COMPLETED")`` contests, all started long ago."""
    db = ContestDatabase(":memory:")
    db.ensure_schema()
    for sport, dk_id, status in contests:
        db.conn.execute(
            "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
            "entry_fee, entry_count, max_entry_count) VALUES (?, ?, 'Main', '2024-01-01 00:00:00', 1, 1000, 100, "
            "50, 0, 1)",
            (dk_id, sport),
        )
        if status == "COMPLETED":
            db.update_contest(dk_id, positions_paid=10, status="COMPLETED", completed=1, now=_NOW)
    db.conn.commit()
    return db


class _Fetch:
    """A fetch recording its calls and returning an empty ``FetchedContest``; ``raises[sport]`` scripts errors."""

    def __init__(self, standings: ContestStandings) -> None:
        self._standings = standings
        self.calls: list[tuple[str, int]] = []
        self.raises: dict[str, BaseException] = {}

    def __call__(self, sport: type[Sport], row: ContestRow) -> FetchedContest:
        self.calls.append((sport.name, int(row.dk_id)))
        if sport.name in self.raises:
            raise self.raises[sport.name]
        return FetchedContest(sport=sport, contest=row, standings=self._standings, vip_lineups=[])


@pytest.fixture
def fetch(make_standings) -> _Fetch:
    return _Fetch(make_standings())


def _selection_messages(caplog):
    return [r.getMessage() for r in caplog.records if r.name == live_selection.logger.name]


def test_select_live_contests_fetches_each_live_contest_and_logs_one_summary_for_the_idle_ones(caplog, fetch):
    db = _db(("NFL", 123, "LIVE"))
    names = ["NBA", "NFL", "NHL"]

    with caplog.at_level(logging.DEBUG):
        fetched = live_selection.select_live_contests(db, names, _CHOICES, fetch, _NOW)

    assert {name: int(contest.contest.dk_id) for name, contest in fetched.items()} == {"NFL": 123}
    assert fetch.calls == [("NFL", 123)]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert _selection_messages(caplog) == [
        "contest_selection selected=NFL no_live=2 requested=3",
        "contest_selection idle=NBA,NHL",
    ]
    assert [r.levelname for r in caplog.records if r.name == live_selection.logger.name] == ["INFO", "DEBUG"]


def test_select_live_contests_summary_when_nothing_is_live(caplog, fetch):
    with caplog.at_level(logging.INFO):
        assert live_selection.select_live_contests(_db(), ["NBA", "NFL"], _CHOICES, fetch, _NOW) == {}

    assert _selection_messages(caplog) == ["contest_selection selected=none no_live=2 requested=2"]
    assert fetch.calls == []


def test_a_sport_with_unavailable_or_unparseable_standings_is_skipped_quietly(caplog, fetch):
    db = _db(("NFL", 1, "LIVE"), ("NBA", 2, "LIVE"), ("NHL", 3, "LIVE"))
    fetch.raises = {"NFL": StandingsUnavailableError("x"), "NBA": StandsParseError("y")}

    with caplog.at_level(logging.INFO):
        fetched = live_selection.select_live_contests(db, ["NFL", "NBA", "NHL"], _CHOICES, fetch, _NOW)

    assert list(fetched) == ["NHL"]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_an_unexpected_sport_error_is_isolated_logged_and_not_idle(caplog, fetch):
    db = _db(("NBA", 2, "LIVE"), ("NFL", 1, "LIVE"))
    fetch.raises = {"NBA": RuntimeError("Unable to parse range")}

    with caplog.at_level(logging.DEBUG):
        fetched = live_selection.select_live_contests(db, ["NBA", "NFL", "NHL"], _CHOICES, fetch, _NOW)

    assert list(fetched) == ["NFL"]
    (error,) = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert error.getMessage() == "contest_selection sport=NBA failed unexpectedly; skipping it"
    assert error.exc_info is not None
    assert error.exc_info[0] is RuntimeError
    assert _selection_messages(caplog) == [
        "contest_selection sport=NBA failed unexpectedly; skipping it",
        "contest_selection selected=NFL no_live=1 requested=3",
        "contest_selection failed=NBA",
        "contest_selection idle=NHL",
    ]


def test_base_exceptions_still_propagate(fetch):
    fetch.raises = {"NFL": KeyboardInterrupt()}

    with pytest.raises(KeyboardInterrupt):
        live_selection.select_live_contests(_db(("NFL", 1, "LIVE")), ["NFL"], {"NFL": NFLSport}, fetch, _NOW)


def test_a_completed_contest_in_the_window_fills_an_idle_sport(fetch):
    db = _db(("NFL", 900, "COMPLETED"))

    filled, _unreadable = live_selection._recently_completed_contests(
        db, ["NFL"], _CHOICES, _NOW + datetime.timedelta(hours=17), fetch
    )

    assert {name: int(contest.contest.dk_id) for name, contest in filled.items()} == {"NFL": 900}


def test_no_completed_contest_fills_once_the_window_has_closed(fetch):
    db = _db(("NFL", 900, "COMPLETED"))

    filled, _unreadable = live_selection._recently_completed_contests(
        db, ["NFL"], _CHOICES, _NOW + datetime.timedelta(hours=19), fetch
    )

    assert filled == {}
    assert fetch.calls == []


def test_a_completed_fill_whose_standings_are_unavailable_is_skipped(fetch):
    fetch.raises = {"NFL": StandingsUnavailableError("gone")}

    filled, unreadable = live_selection._recently_completed_contests(
        _db(("NFL", 900, "COMPLETED")), ["NFL"], _CHOICES, _NOW, fetch
    )

    assert (filled, unreadable) == ({}, {"NFL"})


def test_a_live_pick_without_a_contest_row_is_logged_and_left_idle(monkeypatch, caplog, fetch):
    db = _db(("NFL", 123, "LIVE"))
    monkeypatch.setattr(db, "get_contest_by_id", lambda _dk_id: None)  # the row vanished after the pick

    with caplog.at_level(logging.INFO):
        fetched = live_selection.select_live_contests(db, ["NFL"], _CHOICES, fetch, _NOW)

    assert fetched == {}
    assert fetch.calls == []
    assert _selection_messages(caplog) == [
        "contest_selection sport=NFL dk_id=123 has no contest row; skipping it",
        "contest_selection selected=none no_live=1 requested=1",
    ]
    assert [r.levelname for r in caplog.records if r.name == live_selection.logger.name] == ["WARNING", "INFO"]


class _Writer:
    """The sheet writer, keeping the sport of each contest it is asked to write."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def write(self, fetched: FetchedContest) -> None:
        self.written.append(fetched.sport.name)


class _FailingCandidatesDb:
    """The collector's contest DB, failing every read, so each sport's collection raises."""

    def get_contest_by_id(self, _dk_id):
        raise sqlite3.OperationalError("database is locked")

    def get_live_contest_candidates(self, *_args, **_kwargs):
        raise sqlite3.OperationalError("database is locked")

    def close(self) -> None:
        pass


def _build(tmp_path, sports, *, dk, contest_db, sources_db, vips, writer):
    """``build_live_snapshot`` over ``sports``; the collector reads ``sources_db``, the selection ``contest_db``."""

    @contextmanager
    def open_sources():
        yield SnapshotSources(dk=dk, contest_db=sources_db, now=_NOW, salary_dir=tmp_path, vips=vips)

    with fixed_clock(_NOW):  # the envelope's `generated_at` reads the clock
        return live_selection.build_live_snapshot(
            sports,
            processor=writer,
            contest_db=contest_db,
            now=_NOW,
            open_sources=open_sources,
        )


def test_a_failing_collection_still_writes_every_live_sport_and_propagates(tmp_path, fake_dk):
    db = _db(("CFB", 1, "LIVE"), ("NFL", 2, "LIVE"))
    writer = _Writer()

    with pytest.raises(sqlite3.OperationalError, match="database is locked"):
        _build(
            tmp_path,
            ["CFB", "NFL"],
            dk=fake_dk,
            contest_db=db,
            sources_db=_FailingCandidatesDb(),
            vips=(),
            writer=writer,
        )

    assert writer.written == ["CFB", "NFL"]


def test_a_failed_vip_lineup_fetch_still_publishes_and_writes_the_sport(tmp_path, dk_track_vip_entries):
    db = _db(("NFL", 123, "LIVE"))
    db.update_contest(123, positions_paid=1, status="LIVE", completed=0, now=_NOW)  # the snapshot needs a state
    writer = _Writer()

    payload = _build(
        tmp_path, ["NFL"], dk=dk_track_vip_entries, contest_db=db, sources_db=db, vips=("UserB",), writer=writer
    )

    assert payload is not None
    assert list(payload["sports"]) == ["nfl"]
    assert payload["sports"]["nfl"]["contests"][0]["vip_lineups"] == []
    assert writer.written == ["NFL"]
