"""The feed's ``upcoming_contests``: which contest it names, and what a snapshot holds around a contest's start."""

import datetime
from contextlib import contextmanager

import pytest

from dk_results.contest_fetch import StandingsUnavailableError
from dk_results.domain.sport import get_sport_choices
from dk_results.feed import live_selection
from dk_results.feed.completed_cache import CompletedContestCache
from dk_results.feed.object_store import ObjectStoreError
from dk_results.feed.published import read_last_published
from dk_results.feed.upcoming import upcoming_contests
from dk_results.persistence.notification_store import NotificationStore, VipScan
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.sport_processor import SportProcessor
from tests.clock_lock import fixed_clock
from tests.feed.conftest import FakeStore

# 2:30 PM Eastern, the zone the feed tests run in.
_NOW = datetime.datetime(2026, 10, 10, 18, 30, tzinfo=datetime.UTC)
_CHOICES = get_sport_choices()


def _add(db, dk_id, start, *, sport="NBA", fee=25, name="Main", status=None, day="2026-10-10", draft_group=1):
    db.conn.execute(
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
        "entry_fee, entry_count, max_entry_count) VALUES (?, ?, ?, ?, ?, 1000, 100, ?, 0, 1)",
        (dk_id, sport, name, f"{day} {start}", draft_group, fee),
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


def test_a_started_contest_keeps_the_completeness_it_had_at_its_start(db):
    _add(db, 1, "12:00:00")
    _scan(db, 1, ("vip_a",), read="11:55:00")
    row = db.get_contest_by_id(1)

    assert _section(db, waiting={"NBA": row})["nba"]["vips_complete"] is True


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
    (error,) = [record for record in caplog.records if record.name == "dk_results.feed.upcoming"]
    assert (error.levelname, error.getMessage()) == ("ERROR", "upcoming_contest sport=NBA failed; leaving it out")


class _Writer(SportProcessor):
    def __init__(self):
        """No sheet or Discord: nothing is fetched, so nothing is written."""


class _UnreadableDk:
    """A DraftKings port with nothing to give; ``draft_groups`` records each salary download asked for."""

    def __init__(self):
        self.draft_groups = []

    def download_salary_csv(self, sport, draft_group, filename):
        self.draft_groups.append(draft_group)
        raise StandingsUnavailableError(str(draft_group))


def _build(tmp_path, db, dk, last_published=None):
    """``build_live_snapshot`` for NBA over ``dk``."""

    @contextmanager
    def open_sources():
        yield SnapshotSources(dk=dk, contest_db=db, now=_NOW, salary_dir=tmp_path, vips=())

    with fixed_clock(_NOW):
        return live_selection.build_live_snapshot(
            ["NBA"],
            processor=_Writer(),
            contest_db=db,
            now=_NOW,
            open_sources=open_sources,
            completed_cache=CompletedContestCache(tmp_path / "completed"),
            last_published=last_published,
        )


def _published(dk_id, *, ago=datetime.timedelta(minutes=10)):
    """A reader of a last snapshot that carries ``dk_id``'s live data, taken ``ago`` before now."""
    snapshot = {
        "snapshot_at": (_NOW - ago).isoformat(),
        "sports": {"nba": {"contests": [{"contest_id": str(dk_id)}]}},
    }
    return lambda: snapshot


@pytest.fixture
def dk():
    return _UnreadableDk()


def test_a_snapshot_is_published_with_only_an_upcoming_contest(tmp_path, db, dk):
    _add(db, 1, "15:00:00")

    snapshot = _build(tmp_path, db, dk)

    assert snapshot["sports"] == {}
    assert snapshot["upcoming_contests"]["nba"]["contest_id"] == "1"


def test_a_started_contest_without_live_data_stays_ahead_of_the_next_one(tmp_path, db, dk):
    _add(db, 1, "14:00:00")
    _add(db, 2, "19:00:00")

    snapshot = _build(tmp_path, db, dk)

    assert snapshot["upcoming_contests"]["nba"]["contest_id"] == "1"


def test_nothing_is_published_over_a_live_contest_that_stopped_being_readable(tmp_path, db, dk):
    _add(db, 1, "11:00:00")
    _add(db, 2, "19:00:00")

    assert _build(tmp_path, db, dk) is None


def test_nothing_is_published_when_there_is_no_contest_at_all(tmp_path, db, dk):
    assert _build(tmp_path, db, dk) is None


def test_an_unreadable_final_is_kept_while_a_started_contest_has_no_live_data(tmp_path, db, dk):
    _add(db, 9, "09:00:00", status="COMPLETED", draft_group=9)
    _add(db, 1, "14:00:00")

    assert _build(tmp_path, db, dk) is None
    assert dk.draft_groups == [1, 9]


def test_an_unreadable_final_is_not_replaced_by_an_upcoming_only_snapshot(tmp_path, db, dk):
    _add(db, 9, "09:00:00", status="COMPLETED", draft_group=9)
    _add(db, 2, "19:00:00")

    assert _build(tmp_path, db, dk) is None


def test_a_contest_never_closed_stops_holding_back_the_upcoming_one_after_a_day(tmp_path, db, dk):
    _add(db, 1, "11:00:00", day="2026-10-08")
    _add(db, 2, "19:00:00")

    assert _build(tmp_path, db, dk)["upcoming_contests"]["nba"]["contest_id"] == "2"


@pytest.mark.parametrize("earlier_final", [False, True])
def test_a_failed_fetch_early_in_a_published_contest_keeps_its_live_data(tmp_path, db, dk, earlier_final):
    if earlier_final:
        _add(db, 9, "09:00:00", status="COMPLETED", draft_group=9)
    _add(db, 1, "14:00:00")

    assert _build(tmp_path, db, dk, _published(1)) is None


def test_a_published_contest_days_past_its_start_keeps_its_live_data(tmp_path, db, dk):
    _add(db, 1, "11:00:00", day="2026-10-08")
    _add(db, 2, "19:00:00")

    assert _build(tmp_path, db, dk, _published(1)) is None


def test_a_contest_unread_for_a_day_stops_holding_back_the_upcoming_one(tmp_path, db, dk):
    _add(db, 1, "11:00:00", day="2026-10-08")
    _add(db, 2, "19:00:00")

    snapshot = _build(tmp_path, db, dk, _published(1, ago=datetime.timedelta(hours=25)))

    assert snapshot["upcoming_contests"]["nba"]["contest_id"] == "2"


@pytest.mark.parametrize("last_published", [lambda: None, _published(9)])
def test_a_contest_never_published_is_listed_as_waiting(tmp_path, db, dk, last_published):
    _add(db, 9, "09:00:00", status="COMPLETED", draft_group=9)
    db.conn.execute("UPDATE contests SET completed_at = NULL WHERE dk_id = 9")
    _add(db, 1, "14:00:00")

    assert _build(tmp_path, db, dk, last_published)["upcoming_contests"]["nba"]["contest_id"] == "1"


def test_a_last_snapshot_that_cannot_be_read_is_kept(tmp_path, db, dk):
    _add(db, 1, "14:00:00")

    def unreadable():
        raise ObjectStoreError("latest.json")

    assert _build(tmp_path, db, dk, unreadable) is None


def test_the_last_published_snapshot_is_the_one_latest_names():
    store = FakeStore()
    assert read_last_published(store) is None

    store.put_json("snapshots/a.json", {"sports": {}})
    store.put_json("latest.json", {"latest_snapshot_path": "snapshots/a.json"})

    assert read_last_published(store) == {"sports": {}}
