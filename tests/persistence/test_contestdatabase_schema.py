"""Connections and schema migration."""

import logging
import sqlite3

from persistence.builders import T0 as _T0
from persistence.builders import complete_contest as _complete
from persistence.builders import insert_contest

from dk_results.persistence.contestdatabase import ContestDatabase


def test_from_connection_shares_the_connection():
    conn = sqlite3.connect(":memory:")
    try:
        db = ContestDatabase.from_connection(conn)
        assert db.conn is conn
        db.ensure_schema()
        # A write through the wrapper is visible on the same connection.
        insert_contest(db, dk_id=1, status="LIVE")
        assert conn.execute("SELECT COUNT(*) FROM contests").fetchone()[0] == 1
    finally:
        conn.close()


def test_ensure_schema_migrates_preexisting_database_file(tmp_path):
    """A pre-existing on-disk db file lacking the new cash-line columns
    should be migrated in place, not just a fresh one (ADR-0011)."""
    db_path = str(tmp_path / "contests.db")

    # Simulate a database file created before the cash-line columns existed.
    legacy_conn = sqlite3.connect(db_path)
    legacy_conn.execute(
        """
        CREATE TABLE "contests" (
            "dk_id" INTEGER PRIMARY KEY,
            "sport" varchar(10) NOT NULL,
            "name"  varchar(50) NOT NULL,
            "start_date"    datetime NOT NULL,
            "draft_group"   INTEGER NOT NULL,
            "total_prizes"  INTEGER NOT NULL,
            "entries"       INTEGER NOT NULL,
            "positions_paid"        INTEGER,
            "entry_fee"     INTEGER NOT NULL,
            "entry_count"   INTEGER NOT NULL,
            "max_entry_count"       INTEGER NOT NULL,
            "completed"     INTEGER NOT NULL DEFAULT 0,
            "status"        TEXT
        );
        """
    )
    legacy_conn.execute(
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
        "entry_fee, entry_count, max_entry_count) VALUES (1, 'NBA', 'Contest', '2024-01-01 00:00:00', "
        "1, 1000, 100, 25, 0, 1)"
    )
    legacy_conn.commit()
    legacy_conn.close()

    db = ContestDatabase(db_path)
    try:
        db.ensure_schema()
        db.persist_standings_cash_snapshot(1, rank=25, points=142.5, statuses=[])
        snapshot = db.get_standings_cash_snapshot(1)
        assert snapshot is not None
        assert snapshot.cash_line == (25, 142.5)
    finally:
        db.close()


def test_connecting_is_not_logged(caplog):
    with caplog.at_level(logging.DEBUG):
        ContestDatabase(":memory:")

    connecting = [r for r in caplog.records if "Connecting to contests DB" in r.getMessage()]
    assert connecting == []


def test_ensure_schema_adds_completed_at_to_preexisting_database_file(tmp_path):
    db_path = str(tmp_path / "contests.db")
    legacy_conn = sqlite3.connect(db_path)
    legacy_conn.execute(
        """
        CREATE TABLE "contests" (
            "dk_id" INTEGER PRIMARY KEY,
            "sport" varchar(10) NOT NULL,
            "name"  varchar(50) NOT NULL,
            "start_date"    datetime NOT NULL,
            "draft_group"   INTEGER NOT NULL,
            "total_prizes"  INTEGER NOT NULL,
            "entries"       INTEGER NOT NULL,
            "positions_paid"        INTEGER,
            "entry_fee"     INTEGER NOT NULL,
            "entry_count"   INTEGER NOT NULL,
            "max_entry_count"       INTEGER NOT NULL,
            "completed"     INTEGER NOT NULL DEFAULT 0,
            "status"        TEXT
        );
        """
    )
    legacy_conn.execute(
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
        "entry_fee, entry_count, max_entry_count) VALUES (1, 'NBA', 'Contest', '2024-01-01 00:00:00', "
        "1, 1000, 100, 25, 0, 1)"
    )
    legacy_conn.commit()
    legacy_conn.close()

    db = ContestDatabase(db_path)
    try:
        db.ensure_schema()
        db.ensure_schema()  # idempotent
        _complete(db, 1, _T0)
        assert db.get_recently_completed_contest("NBA", now=_T0) is not None
    finally:
        db.close()
