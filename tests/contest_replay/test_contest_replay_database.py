"""The command takes a contest's completed_at from the contest database."""

from __future__ import annotations

from dk_results.cli import contest_replay
from tests.contest_replay.replay_builders import NOW, MemoryStore


def test_the_lookup_reads_completed_at_from_the_contest_database(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    database = contest_replay.ContestDatabase(str(contest_replay.state.contests_db_path()))
    database.ensure_schema()
    database.conn.execute(
        "INSERT INTO contests (sport, dk_id, name, start_date, draft_group, total_prizes, entries, entry_fee, "
        "entry_count, max_entry_count, completed, status, completed_at) VALUES "
        "('NFL', 100, 'Synthetic', '2026-12-13 13:00:00', 1, 100, 20, 1, 20, 1, 1, 'COMPLETED', "
        "'2026-12-13T22:00:00Z')"
    )
    database.conn.commit()
    database.close()

    lookup = contest_replay._completed_at_lookup()

    assert (lookup("100"), lookup("101")) == ("2026-12-13T22:00:00Z", None)


def test_without_a_contest_database_the_command_uses_the_snapshots_alone(tmp_path, monkeypatch, caplog) -> None:
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    assert contest_replay.main(["--dry-run"], store=MemoryStore(), now=NOW) == 0
    assert "no contest database" in caplog.text
