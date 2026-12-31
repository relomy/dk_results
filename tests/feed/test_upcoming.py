"""The feed's ``upcoming_contests``: which contest it names, and what a snapshot holds around a contest's start."""

import datetime
from contextlib import contextmanager

import pytest

from dk_results.contest_fetch import StandingsUnavailableError
from dk_results.domain.sport import get_sport_choices
from dk_results.feed import live_selection
from dk_results.feed.upcoming import upcoming_contests
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore, VipScan
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor
from tests.clock_lock import fixed_clock

# 2:30 PM Eastern, the zone the feed tests run in.
_NOW = datetime.datetime(2026, 10, 10, 18, 30, tzinfo=datetime.UTC)
_CHOICES = get_sport_choices()


@pytest.fixture
def db():
    contest_db = ContestDatabase(":memory:")
    contest_db.ensure_schema()
    yield contest_db
    contest_db.close()


def _add(db, dk_id, start, *, sport="NBA", fee=25, name="Main", status=None):
    db.conn.execute(
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
        "entry_fee, entry_count, max_entry_count) VALUES (?, ?, ?, ?, 1, 1000, 100, ?, 0, 1)",
        (dk_id, sport, name, f"2026-10-10 {start}", fee),
    )
    if status == "COMPLETED":
        db.update_contest(dk_id, positions_paid=10, status=status, completed=1, now=_NOW)
    db.conn.commit()


def _scan(db, dk_id, names, *, read="14:20:00", complete=True):
    stamp = datetime.datetime.fromisoformat(f"2026-10-10 {read}")
    NotificationStore(db.conn).save_vip_scan(dk_id, VipScan(names, complete, 1, stamp, stamp))


def _section(db, sports=("NBA",), waiting=None):
    return upcoming_contests(db, _CHOICES, list(sports), waiting or {}, _NOW)


def test_the_entry_names_the_alerts_pick_and_its_vips(db):
    _add(db, 1, "15:00:00")
    _add(db, 2, "19:00:00", name="Late")
    _scan(db, 2, ("vip_b",))

    assert _section(db) == {
        "nba": {
            "contest_id": "2",
            "contest_key": "nba:2",
            "name": "Late",
            "draftkings_sport": "NBA",
            "start_time": "2026-10-10T23:00:00Z",
            "draftkings_url": "https://www.draftkings.com/contest/gamecenter/2#/",
            "vips": ["vip_b"],
            "vips_complete": True,
            "vips_checked_at": "2026-10-10T18:20:00Z",
        }
    }


def test_an_unread_entrant_list_has_no_checked_time(db):
    _add(db, 1, "15:00:00")

    entry = _section(db)["nba"]

    assert (entry["vips"], entry["vips_complete"]) == ([], False)
    assert "vips_checked_at" not in entry


def test_a_read_too_old_to_be_complete_is_not_called_complete(db):
    _add(db, 1, "19:00:00")
    _scan(db, 1, ("vip_a",), read="09:00:00")

    assert _section(db)["nba"]["vips_complete"] is False


def test_a_sport_with_no_contest_to_start_is_left_out(db):
    assert _section(db, ["NBA", "NFL"]) == {}


def test_a_sport_that_cannot_be_read_is_left_out_and_the_others_kept(db, caplog):
    _add(db, 1, "15:00:00")
    _add(db, 2, "15:00:00", sport="NFL", fee=100)
    db.conn.execute("DROP TABLE IF EXISTS contest_vip_scans")
    NotificationStore(db.conn)
    db.conn.execute(
        "INSERT INTO contest_vip_scans (dk_id, vip_names, complete, pages, scanned_at, attempted_at) "
        "VALUES (1, 'not json', 1, 1, NULL, '2026-10-10 14:00:00')"
    )

    assert list(_section(db, ["NBA", "NFL"])) == ["nfl"]
    assert "upcoming_contest sport=NBA failed" in caplog.text


class _Writer(SportProcessor):
    def __init__(self):
        """No sheet or Discord: a write is a test failure."""

    def write(self, fetched):
        raise AssertionError("nothing is live")


def _build(tmp_path, db, fake_dk, monkeypatch):
    """``build_live_snapshot`` for NBA with every live contest's standings unavailable."""

    def unavailable(sources):
        def fetch(sport, row):
            raise StandingsUnavailableError(str(row.dk_id))

        return fetch

    monkeypatch.setattr(live_selection, "fetch_with", unavailable)

    @contextmanager
    def open_sources():
        yield SnapshotSources(dk=fake_dk, contest_db=db, now=_NOW, salary_dir=tmp_path, vips=())

    with fixed_clock(_NOW):
        return live_selection.build_live_snapshot(
            ["NBA"], processor=_Writer(), contest_db=db, now=_NOW, open_sources=open_sources
        )


@pytest.fixture
def fake_dk():
    return object()


def test_a_snapshot_is_published_with_only_an_upcoming_contest(tmp_path, db, fake_dk, monkeypatch):
    _add(db, 1, "15:00:00")

    snapshot = _build(tmp_path, db, fake_dk, monkeypatch)

    assert snapshot["sports"] == {}
    assert snapshot["upcoming_contests"]["nba"]["contest_id"] == "1"


def test_a_started_contest_without_live_data_stays_ahead_of_the_next_one(tmp_path, db, fake_dk, monkeypatch):
    _add(db, 1, "14:00:00")
    _add(db, 2, "19:00:00")

    snapshot = _build(tmp_path, db, fake_dk, monkeypatch)

    assert snapshot["upcoming_contests"]["nba"]["contest_id"] == "1"


def test_nothing_is_published_over_a_live_contest_that_stopped_being_readable(tmp_path, db, fake_dk, monkeypatch):
    _add(db, 1, "11:00:00")
    _add(db, 2, "19:00:00")

    assert _build(tmp_path, db, fake_dk, monkeypatch) is None


def test_nothing_is_published_when_there_is_no_contest_at_all(tmp_path, db, fake_dk, monkeypatch):
    assert _build(tmp_path, db, fake_dk, monkeypatch) is None


def test_the_last_final_is_still_fetched_while_a_started_contest_has_no_live_data(tmp_path, db, fake_dk, monkeypatch):
    _add(db, 9, "09:00:00", status="COMPLETED")
    _add(db, 1, "14:00:00")
    fetched = []
    monkeypatch.setattr(
        live_selection._CompletedFills,
        "fetch",
        lambda self, sport, row: fetched.append(int(row.dk_id)) or _unreadable(),
    )

    _build(tmp_path, db, fake_dk, monkeypatch)

    assert fetched == [9]


def _unreadable():
    raise StandingsUnavailableError("9")
