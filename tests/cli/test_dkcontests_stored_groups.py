"""`dkcontests --sport-class` reads the stored draft groups read-only, and only for a sport whose rules use them."""

import sqlite3

from dk_results.cli import dkcontests
from dk_results.domain.sport import NBASport, NFLShowdownSport
from dk_results.persistence.contestdatabase import ContestDatabase


def _seed_contests_db(path, draft_groups):
    db = ContestDatabase(str(path))
    db.ensure_schema()
    for dk_id, draft_group in enumerate(draft_groups, start=1):
        db.conn.execute(
            "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries,"
            " entry_fee, entry_count, max_entry_count) VALUES (?, 'NFLShowdown', 'n', '2026-12-27 20:20:00', ?, 1, 2, 25, 0, 1)",
            (dk_id, draft_group),
        )
    db.conn.commit()
    db.close()


def test_a_sport_that_reads_no_stored_groups_needs_no_state_dir(monkeypatch):
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    assert dkcontests._read_stored_draft_groups(NBASport) == set()


def test_a_missing_contests_db_is_empty_and_is_not_created(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    assert dkcontests._read_stored_draft_groups(NFLShowdownSport) == set()
    assert list(tmp_path.iterdir()) == []


def test_a_contests_db_without_the_table_is_empty_and_left_unmigrated(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    sqlite3.connect(tmp_path / "contests.db").close()

    assert dkcontests._read_stored_draft_groups(NFLShowdownSport) == set()
    conn = sqlite3.connect(tmp_path / "contests.db")
    assert conn.execute("SELECT name FROM sqlite_master").fetchall() == []
    conn.close()


def test_the_stored_draft_groups_of_the_sport_are_read(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    _seed_contests_db(tmp_path / "contests.db", [111, 222])

    assert dkcontests._read_stored_draft_groups(NFLShowdownSport) == {111, 222}
