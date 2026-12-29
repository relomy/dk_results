"""`dkcontests --sport-class` reads the stored draft groups read-only, and only for a sport whose rules use them."""

import argparse
import datetime
import sqlite3

import pytest

from dk_results.cli import dkcontests
from dk_results.domain.sport import NBASport, NFLShowdownSport
from dk_results.lobby.draft_group_filter import SkippedDraftGroup
from dk_results.lobby.fetch import SportClassContests
from dk_results.lobby.stored_draft_groups import read_stored_draft_groups
from dk_results.persistence.contestdatabase import ContestDatabase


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


def test_a_missing_contests_db_is_empty_and_is_not_created(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))

    assert read_stored_draft_groups(NFLShowdownSport) == set()
    assert list(tmp_path.iterdir()) == []


def test_a_contests_db_without_the_table_is_empty_and_left_unmigrated(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    sqlite3.connect(tmp_path / "contests.db").close()

    assert read_stored_draft_groups(NFLShowdownSport) == set()
    conn = sqlite3.connect(tmp_path / "contests.db")
    assert conn.execute("SELECT name FROM sqlite_master").fetchall() == []
    conn.close()


def test_the_stored_draft_groups_of_the_sport_are_read(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    _seed_contests_db(tmp_path / "contests.db", [111, 222])

    assert read_stored_draft_groups(NFLShowdownSport) == {111, 222}


def test_sport_class_mode_passes_the_injected_readers_groups_to_the_lobby_load(monkeypatch):
    seen = {}

    def fake_load(sport_cls, **kwargs):
        seen["sport_cls"] = sport_cls
        seen.update(kwargs)
        return SportClassContests([], set())

    monkeypatch.setattr(dkcontests, "load_sport_class_contests", fake_load)
    args = argparse.Namespace(sport_class="NFLShowdown", draft_group=[5])

    dkcontests._load_contests_for_args(
        args, {"NFLShowdown": NFLShowdownSport}, read_stored_draft_groups=lambda _sport: {9}
    )

    assert seen == {
        "sport_cls": NFLShowdownSport,
        "stored_draft_groups": {9},
        "include_draft_groups": [5],
    }


def test_sport_class_mode_prints_each_skipped_game_with_its_reason(monkeypatch, capsys):
    skipped = [
        SkippedDraftGroup(
            158551,
            datetime.datetime(2026, 12, 27, 16, 25),
            "(SF @ KC)",
            "overlaps (TEN @ LV) dg 158550 at 2026-12-27 16:05",
        ),
        SkippedDraftGroup(158552, None, None, "tag  is not Featured"),
    ]
    monkeypatch.setattr(
        dkcontests, "load_sport_class_contests", lambda _cls, **_kwargs: SportClassContests([], set(), skipped)
    )
    args = argparse.Namespace(sport_class="NFLShowdown", draft_group=[])

    dkcontests._load_contests_for_args(
        args, {"NFLShowdown": NFLShowdownSport}, read_stored_draft_groups=lambda _sport: set()
    )

    assert capsys.readouterr().out == (
        "Not tracked (--draft-group picks one anyway):\n"
        "  dg 158551 (SF @ KC) 2026-12-27 16:25: overlaps (TEN @ LV) dg 158550 at 2026-12-27 16:05\n"
        "  dg 158552 <<none>> <<no start>>: tag  is not Featured\n"
    )


def test_a_relative_state_dir_is_read_like_the_other_readers_do(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "state").mkdir()
    _seed_contests_db(tmp_path / "state" / "contests.db", [111])
    monkeypatch.setenv("DFS_STATE_DIR", "state")

    assert read_stored_draft_groups(NFLShowdownSport) == {111}


def test_a_database_error_other_than_a_missing_table_is_not_read_as_no_stored_groups(monkeypatch, tmp_path):
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    conn = sqlite3.connect(tmp_path / "contests.db")
    conn.execute("CREATE TABLE contests (sport TEXT)")
    conn.close()

    with pytest.raises(sqlite3.OperationalError, match="no such column"):
        read_stored_draft_groups(NFLShowdownSport)
