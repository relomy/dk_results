"""`update_contests.py` and `find_new_double_ups.py` touch their marker only when a run worked."""

import datetime
import logging
import os
import sqlite3
import sys

import pytest
from requests.cookies import RequestsCookieJar

from dk_results import run_marker
from dk_results.cli import find_new_double_ups, update_contests
from dk_results.config import RuntimeSettings
from dk_results.persistence.contestdatabase import ContestDatabase
from tests.clock_lock import fixed_clock

NOW = datetime.datetime(2026, 12, 14, 12, 0, tzinfo=datetime.UTC)
UPDATE = "update_contests.last-success"
FIND = "find_new_double_ups.last-success"


@pytest.fixture(autouse=True)
def _frozen_clock():
    with fixed_clock(NOW):
        yield


class _Details:
    """DraftKings contest details by id: a status to report, or an exception to raise."""

    def __init__(self, statuses):
        self.statuses = statuses

    def get_contest_detail(self, dk_id, timeout=None):
        status = self.statuses[dk_id]
        if isinstance(status, Exception):
            raise status
        detail = {"payoutSummary": [{"maxPosition": 10}], "contestStateDetail": status, "maximumEntries": 100}
        return {"contestDetail": detail}


@pytest.fixture
def run_update(monkeypatch, tmp_path):
    """``run_update(statuses)``: run ``main()`` over one started, incomplete contest per id in ``statuses``."""
    db_path = tmp_path / "contests.db"
    settings = RuntimeSettings(
        spreadsheet_id="sheet",
        dfs_state_dir=None,
        sheet_gids_file="sheet_gids.yaml",
        sheet_gid_map={},
        discord_notifications_enabled=False,
        contest_warning_minutes=25,
        warning_schedule_file="contest_warning_schedules.yaml",
        warning_schedules={},
        default_warning_schedule=[25],
        dashboard_base_url=None,
        bot_token=None,
        discord_log_file=None,
        discord_channel_id=None,
    )
    monkeypatch.setattr(update_contests, "load_runtime_settings", lambda: settings)
    monkeypatch.setattr(update_contests.state, "contests_db_path", lambda: db_path)

    def run(statuses, *, client=None, sql=""):
        db = ContestDatabase(str(db_path))
        db.ensure_schema()
        db.close()
        conn = sqlite3.connect(db_path)
        conn.executemany(
            "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, entry_fee,"
            " entry_count, max_entry_count) VALUES (?, 'NBA', 'c', '2026-12-01 00:00:00', ?, 1, 100, 25, 1, 1)",
            [(dk_id, dk_id) for dk_id in statuses],
        )
        conn.executescript(sql)
        conn.commit()
        conn.close()
        monkeypatch.setattr(update_contests, "DraftKings", client or (lambda: _Details(statuses)))
        update_contests.main()

    return run


@pytest.mark.parametrize(
    "statuses",
    [
        pytest.param({1: "Live"}, id="synced"),
        pytest.param({}, id="nothing to do"),
        pytest.param({1: "Upcoming"}, id="not live yet"),
        pytest.param({1: RuntimeError("down"), 2: "Live"}, id="one of two failed"),
    ],
)
def test_update_contests_marks_a_run_that_worked(run_update, marker_dir, statuses):
    run_update(statuses)

    assert (marker_dir / UPDATE).is_file()


@pytest.mark.parametrize(
    "statuses",
    [
        pytest.param({1: RuntimeError("down"), 2: ValueError("not json")}, id="every read failed"),
        pytest.param({1: KeyError("contestDetail")}, id="unexpected payload"),
    ],
)
def test_update_contests_does_not_mark_when_every_contest_failed(run_update, marker_dir, statuses):
    run_update(statuses)

    assert not (marker_dir / UPDATE).exists()


def test_update_contests_does_not_mark_when_the_state_cannot_be_stored(run_update, marker_dir):
    refuse = "CREATE TRIGGER refuse BEFORE UPDATE ON contests BEGIN SELECT RAISE(ABORT, 'read only'); END;"

    run_update({1: "Live"}, sql=refuse)

    assert not (marker_dir / UPDATE).exists()


def test_update_contests_does_not_mark_when_every_write_fails_beside_an_unchanged_contest(run_update, marker_dir):
    refuse = "CREATE TRIGGER refuse BEFORE UPDATE ON contests BEGIN SELECT RAISE(ABORT, 'read only'); END;"

    run_update({1: "Live", 2: "Upcoming"}, sql=refuse)

    assert not (marker_dir / UPDATE).exists()


def test_update_contests_does_not_mark_when_the_contests_cannot_be_listed(run_update, marker_dir, monkeypatch):
    monkeypatch.setattr(ContestDatabase, "get_incomplete_contests", lambda _self, *, now: None)

    run_update({})

    assert not (marker_dir / UPDATE).exists()


def test_update_contests_does_not_mark_without_a_draftkings_client(run_update, marker_dir):
    def no_client():
        raise RuntimeError("no cookies")

    run_update({}, client=no_client)

    assert not (marker_dir / UPDATE).exists()


def test_update_contests_does_not_mark_after_a_caught_error(run_update, marker_dir, monkeypatch):
    def boom(_path):
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(update_contests.sqlite3, "connect", boom)

    update_contests.main()

    assert not (marker_dir / UPDATE).exists()


@pytest.fixture
def run_find(monkeypatch, tmp_path):
    """``run_find(lobby)``: run ``main()`` for NFL with ``lobby()`` as the DraftKings lobby's JSON."""
    monkeypatch.setattr(find_new_double_ups, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(find_new_double_ups, "_load_lobby_cookies", RequestsCookieJar)
    monkeypatch.setattr(find_new_double_ups.state, "contests_db_path", lambda: tmp_path / "contests.db")
    monkeypatch.setenv("DISCORD_WEBHOOK", "")
    monkeypatch.setattr(sys, "argv", ["prog", "-s", "NFL"])

    def run(lobby):
        class Response:
            def json(self):
                return lobby()

        monkeypatch.setattr("requests.get", lambda *_a, **_k: Response())
        find_new_double_ups.main()

    return run


def test_find_new_double_ups_marks_a_run_with_nothing_to_find(run_find, marker_dir):
    run_find(lambda: {"Contests": [], "DraftGroups": []})

    assert (marker_dir / FIND).is_file()


def _errors(caplog):
    """Each ERROR record's message and the cause of the exception it logged."""
    return [(r.getMessage(), str(r.exc_info[1].__cause__)) for r in caplog.records if r.levelno == logging.ERROR]


def test_find_new_double_ups_does_not_mark_a_failed_run(run_find, marker_dir, caplog):
    def down():
        raise ValueError("not json")

    with pytest.raises(SystemExit) as exited:
        run_find(down)

    assert exited.value.code == 1
    assert _errors(caplog) == [("lobby read failed for NFL", "not json")]
    assert not (marker_dir / FIND).exists()


def test_mark_success_refreshes_an_old_marker(marker_dir):
    marker = marker_dir / UPDATE
    marker.touch()
    os.utime(marker, (0, 0))

    run_marker.mark_success("update_contests")

    assert marker.stat().st_mtime > 0


def test_a_marker_that_cannot_be_written_is_logged_and_changes_nothing(
    run_find, marker_dir, monkeypatch, caplog, tmp_path
):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("")
    monkeypatch.setattr(run_marker, "MARKER_DIR", blocker)

    with caplog.at_level(logging.WARNING):
        run_find(lambda: {"Contests": [], "DraftGroups": []})

    (record,) = [r for r in caplog.records if r.name == "dk_results.run_marker"]
    assert (record.levelno, record.getMessage()) == (
        logging.WARNING,
        f"could not write the success marker {blocker / FIND}",
    )
