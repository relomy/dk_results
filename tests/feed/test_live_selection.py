"""Live selection: which sports are live, idle, completed-in-window or failed, and what gets fetched for each."""

import datetime
import logging

import pytest

from dk_results.contest_fetch import FetchedContest, StandingsUnavailableError, StandsParseError
from dk_results.domain.contest_standings import ContestStandings
from dk_results.domain.sport import NFLSport, Sport, get_sport_choices
from dk_results.feed import live_selection
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow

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
        return FetchedContest(contest=row, standings=self._standings, vip_lineups=[])


@pytest.fixture
def fetch(make_standings) -> _Fetch:
    return _Fetch(make_standings())


def _selection_messages(caplog):
    return [r.getMessage() for r in caplog.records if r.name == live_selection.logger.name]


def test_select_live_contests_fetches_each_live_contest_and_logs_one_summary_for_the_idle_ones(caplog, fetch):
    db = _db(("NFL", 123, "LIVE"))
    names = ["NBA", "NFL", "NHL"]

    with caplog.at_level(logging.DEBUG):
        fetched = live_selection.select_live_contests(db, names, _CHOICES, fetch)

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
        assert live_selection.select_live_contests(_db(), ["NBA", "NFL"], _CHOICES, fetch) == {}

    assert _selection_messages(caplog) == ["contest_selection selected=none no_live=2 requested=2"]
    assert fetch.calls == []


def test_a_sport_with_unavailable_or_unparseable_standings_is_skipped_quietly(caplog, fetch):
    db = _db(("NFL", 1, "LIVE"), ("NBA", 2, "LIVE"), ("NHL", 3, "LIVE"))
    fetch.raises = {"NFL": StandingsUnavailableError("x"), "NBA": StandsParseError("y")}

    with caplog.at_level(logging.INFO):
        fetched = live_selection.select_live_contests(db, ["NFL", "NBA", "NHL"], _CHOICES, fetch)

    assert list(fetched) == ["NHL"]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_an_unexpected_sport_error_is_isolated_logged_and_not_idle(caplog, fetch):
    db = _db(("NBA", 2, "LIVE"), ("NFL", 1, "LIVE"))
    fetch.raises = {"NBA": RuntimeError("Unable to parse range")}

    with caplog.at_level(logging.DEBUG):
        fetched = live_selection.select_live_contests(db, ["NBA", "NFL", "NHL"], _CHOICES, fetch)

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
        live_selection.select_live_contests(_db(("NFL", 1, "LIVE")), ["NFL"], {"NFL": NFLSport}, fetch)


def test_a_completed_contest_in_the_window_fills_an_idle_sport(fetch):
    db = _db(("NFL", 900, "COMPLETED"))

    filled = live_selection._recently_completed_contests(
        db, ["NFL"], _CHOICES, _NOW + datetime.timedelta(hours=17), fetch, []
    )

    assert {name: int(contest.contest.dk_id) for name, contest in filled.items()} == {"NFL": 900}


def test_no_completed_contest_fills_once_the_window_has_closed(fetch):
    db = _db(("NFL", 900, "COMPLETED"))

    filled = live_selection._recently_completed_contests(
        db, ["NFL"], _CHOICES, _NOW + datetime.timedelta(hours=19), fetch, []
    )

    assert filled == {}
    assert fetch.calls == []


def test_a_completed_fill_whose_standings_are_unavailable_is_skipped(fetch):
    fetch.raises = {"NFL": StandingsUnavailableError("gone")}

    filled = live_selection._recently_completed_contests(
        _db(("NFL", 900, "COMPLETED")), ["NFL"], _CHOICES, _NOW, fetch, []
    )

    assert filled == {}
