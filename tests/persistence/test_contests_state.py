import sqlite3

import pytest
from dfs_common import state
from persistence.builders import NOW

from dk_results.domain.contest import Contest
from dk_results.persistence.contestdatabase import ContestDatabase


def _payload(dk_id: int):
    return {
        "sd": "1700000000000",
        "n": "Contest",
        "id": dk_id,
        "dg": 1,
        "po": 1000,
        "m": 200,
        "a": 25,
        "ec": 0,
        "mec": 1,
        "attr": {},
        "gameType": "Classic",
        "gameTypeId": 1,
    }


def _columns(db_path) -> list[str]:
    conn = sqlite3.connect(db_path)
    try:
        return [row[1] for row in conn.execute('PRAGMA table_info("contests")')]
    finally:
        conn.close()


def test_insert_contests_writes_shared_db_with_null_status(tmp_path, monkeypatch):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    db = ContestDatabase(str(state.contests_db_path()))
    db.ensure_schema()
    try:
        db.insert_contests([Contest.from_lobby(_payload(101), "GOLF")])
        row = db.get_live_contest("GOLF", entry_fee=25, now=NOW)
        stored = db.conn.execute("SELECT status, completed FROM contests WHERE dk_id = 101").fetchone()
    finally:
        db.close()

    assert row is not None
    assert row[0] == 101
    assert tuple(stored) == (None, 0)


def test_insert_contests_keeps_stored_state_of_existing_contest(tmp_path):
    db = ContestDatabase(str(tmp_path / "contests.db"))
    db.ensure_schema()
    try:
        db.insert_contests([Contest.from_lobby(_payload(101), "GOLF")])
        db.conn.execute("UPDATE contests SET status = 'COMPLETED', completed = 1, completed_at = 'x'")
        db.conn.commit()
        db.insert_contests([Contest.from_lobby(_payload(101), "GOLF")])
        stored = db.conn.execute("SELECT status, completed, completed_at FROM contests").fetchone()
    finally:
        db.close()

    assert tuple(stored) == ("COMPLETED", 1, "x")


def test_ensure_schema_alone_defines_columns_without_updated_at(tmp_path):
    path = tmp_path / "contests.db"
    db = ContestDatabase(str(path))
    db.ensure_schema()
    db.close()

    columns = _columns(path)
    assert "updated_at" not in columns
    assert {"completed_at", "cash_line_rank", "cash_line_points"} <= set(columns)
    assert len(columns) == 16


def test_insert_contests_works_on_database_that_has_updated_at(tmp_path):
    path = tmp_path / "contests.db"
    db = ContestDatabase(str(path))
    db.ensure_schema()
    db.conn.execute("ALTER TABLE contests ADD COLUMN updated_at TEXT NOT NULL DEFAULT '2024-01-01'")
    db.conn.commit()
    try:
        db.insert_contests([Contest.from_lobby(_payload(101), "GOLF")])
        count = db.conn.execute("SELECT COUNT(*) FROM contests").fetchone()[0]
    finally:
        db.close()

    assert count == 1
    assert "updated_at" in _columns(path)


def test_update_contests_main_creates_ensure_schema_columns(tmp_path, monkeypatch):
    from dk_results.cli import update_contests

    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(update_contests, "check_contests_for_completion", lambda _c, _s, _n: None)
    update_contests.main()

    columns = _columns(tmp_path / "contests.db")
    assert "updated_at" not in columns
    assert len(columns) == 16


def test_find_new_double_ups_main_creates_ensure_schema_columns(tmp_path, monkeypatch):
    from dk_results.cli import find_new_double_ups

    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(find_new_double_ups, "_load_lobby_cookies", lambda: None)
    monkeypatch.setattr(find_new_double_ups, "_init_runtime", lambda: None)
    monkeypatch.setattr(find_new_double_ups, "process_sport", lambda *_a, **_k: None)
    monkeypatch.setenv("DISCORD_WEBHOOK", "")
    monkeypatch.setattr("sys.argv", ["prog", "-s", "NFL"])
    find_new_double_ups.main()

    columns = _columns(tmp_path / "contests.db")
    assert "updated_at" not in columns
    assert len(columns) == 16


def test_stale_cookie_alert_creates_ensure_schema_columns(tmp_path, monkeypatch):
    from dk_results.cli import snapshot_feed

    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(snapshot_feed, "alert_if_cookies_stale", lambda *_a, **_k: None)
    snapshot_feed._alert_if_cookies_stale(True, NOW)

    columns = _columns(tmp_path / "contests.db")
    assert "updated_at" not in columns
    assert len(columns) == 16


def test_contests_db_path_requires_env(monkeypatch):
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)
    with pytest.raises(RuntimeError, match="DFS_STATE_DIR"):
        state.contests_db_path()


def test_contests_db_path_logs_info(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    caplog.set_level("INFO")
    path = state.contests_db_path()
    assert path == tmp_path / "contests.db"
    assert "Contests DB path is" in caplog.text
    assert str(path) in caplog.text
    assert "Using contests DB at" not in caplog.text
