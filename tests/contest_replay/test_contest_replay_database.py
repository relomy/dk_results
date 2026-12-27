"""What the command takes from the contest database."""

from __future__ import annotations

import logging

from dfs_common import state

from dk_results.cli.contest_replay import contest_records, main
from dk_results.contest_replay import ContestRecord
from dk_results.persistence.contestdatabase import ContestDatabase
from tests.contest_replay.replay_builders import NOW, MemoryStore


def _database(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    database = ContestDatabase(str(state.contests_db_path()))
    database.ensure_schema()
    for dk_id, status, completed_at in ((100, "COMPLETED", "2026-12-13T22:00:00Z"), (101, "CANCELLED", None)):
        database.conn.execute(
            "INSERT INTO contests (sport, dk_id, name, start_date, draft_group, total_prizes, entries, entry_fee, "
            "entry_count, max_entry_count, completed, status, completed_at) VALUES "
            "('NFL', ?, 'Synthetic', '2026-12-13 13:00:00', 1, 100, 20, 1, 20, 1, 1, ?, ?)",
            (dk_id, status, completed_at),
        )
    database.conn.commit()
    database.close()


def test_records_carry_completed_at_and_cancellation(tmp_path, monkeypatch) -> None:
    _database(tmp_path, monkeypatch)

    record_of = contest_records()

    assert [record_of(i) for i in ("100", "101", "102")] == [
        ContestRecord("2026-12-13T22:00:00Z"),
        ContestRecord(cancelled=True),
        ContestRecord(),
    ]


def test_without_a_contest_database_the_command_uses_the_snapshots_alone(tmp_path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    assert main(["--dry-run"], store=MemoryStore(), now=NOW) == 0
    assert [(r.levelno, r.message) for r in caplog.records if "database" in r.message] == [
        (logging.WARNING, "contest_replay has no contest database; using the snapshots alone")
    ]
