"""``read_stored_draft_groups``: read-only, and only for a sport whose rules use stored rows."""

import sqlite3

import pytest

from dk_results.domain.sport import NBASport, NFLShowdownSport
from dk_results.lobby.stored_draft_groups import read_stored_draft_groups
from dk_results.persistence.contestdatabase import ContestDatabase


@pytest.fixture
def state_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    return tmp_path


def _seed_contests_db(path, draft_groups):
    db = ContestDatabase(str(path))
    db.ensure_schema()
    for dk_id, draft_group in enumerate(draft_groups, start=1):
        db.conn.execute(
            "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries,"
            " entry_fee, entry_count, max_entry_count)"
            " VALUES (?, 'NFLShowdown', 'n', '2026-12-27 20:20:00', ?, 1, 2, 25, 0, 1)",
            (dk_id, draft_group),
        )
    db.conn.commit()
    db.close()


def test_a_sport_that_reads_no_stored_groups_needs_no_state_dir(monkeypatch):
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    assert read_stored_draft_groups(NBASport) == set()


def test_a_missing_contests_db_is_empty_and_is_not_created(state_dir):
    assert read_stored_draft_groups(NFLShowdownSport) == set()
    assert list(state_dir.iterdir()) == []


def test_a_contests_db_without_the_table_is_empty_and_left_unmigrated(state_dir):
    sqlite3.connect(state_dir / "contests.db").close()

    assert read_stored_draft_groups(NFLShowdownSport) == set()
    conn = sqlite3.connect(state_dir / "contests.db")
    assert conn.execute("SELECT name FROM sqlite_master").fetchall() == []
    conn.close()


def test_a_database_error_other_than_a_missing_table_is_not_read_as_no_stored_groups(state_dir):
    conn = sqlite3.connect(state_dir / "contests.db")
    conn.execute("CREATE TABLE contests (sport TEXT)")
    conn.close()

    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        read_stored_draft_groups(NFLShowdownSport)


def test_a_locked_contests_db_raises(state_dir):
    _seed_contests_db(state_dir / "contests.db", [111])
    writer = sqlite3.connect(state_dir / "contests.db")
    writer.execute("BEGIN EXCLUSIVE")

    with pytest.raises(sqlite3.OperationalError, match=r"^database is locked$"):
        read_stored_draft_groups(NFLShowdownSport)
    writer.close()


def test_the_stored_draft_groups_of_the_sport_are_read(state_dir):
    _seed_contests_db(state_dir / "contests.db", [111, 222])

    assert read_stored_draft_groups(NFLShowdownSport) == {111, 222}


def test_a_relative_state_dir_is_read_like_the_other_readers_do(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "state").mkdir()
    _seed_contests_db(tmp_path / "state" / "contests.db", [111])
    monkeypatch.setenv("DFS_STATE_DIR", "state")

    assert read_stored_draft_groups(NFLShowdownSport) == {111}
