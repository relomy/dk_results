"""Read the draft groups a sport already tracks from contests.db, without writing to it (ADR-0023)."""

import sqlite3

from dfs_common import state

from dk_results.domain.sport import Sport
from dk_results.lobby.draft_group_filter import load_stored_draft_groups, needs_stored_draft_groups
from dk_results.persistence.contestdatabase import ContestDatabase


def read_stored_draft_groups(sport: type[Sport]) -> set[int]:
    """The draft groups ``sport`` already tracks; contests.db is only looked up when its rules use them.

    The database opens read-only, so a missing file or a missing table reads as no stored groups
    and no database is created or migrated (``state.contests_db_path()`` does create the state
    folder). Any other database error, such as a lock, raises.
    """
    if not needs_stored_draft_groups(sport):
        return set()
    path = state.contests_db_path().resolve()
    if not path.exists():
        return set()
    db = ContestDatabase.from_connection(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True))
    try:
        return load_stored_draft_groups(sport, db)
    except sqlite3.OperationalError as error:
        if "no such table" not in str(error):  # a lock or an unreadable file must not read as "nothing tracked"
            raise
        return set()  # a contests.db no run has set up yet has no contests table
    finally:
        db.close()
