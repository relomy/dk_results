"""A week's contests, from the contest database (read only) and the saved standings files."""

from __future__ import annotations

import datetime
import logging
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path

from dk_results.domain.sport import get_sport
from dk_results.feed.recent_results import is_final, parse_entries, read_saved_rows, standings_path
from dk_results.persistence.completed_contests import COMPLETED_STATUS

from .results import Contest, ContestInfo, read_contest
from .week import RecapWeek

logger = logging.getLogger(__name__)

_QUERY = (
    "SELECT dk_id, sport, name, start_date, positions_paid, entry_fee, total_prizes FROM contests "
    "WHERE status=? AND substr(start_date, 1, 10) BETWEEN ? AND ? ORDER BY start_date, dk_id"
)


def _info(row: tuple) -> ContestInfo | None:
    """The contest a database row describes; None (logged) when the recap cannot work out what it paid."""
    dk_id, sport_name, name, start, paid_places, entry_fee, total_prizes = row
    sport = get_sport(sport_name)
    if sport is None or not paid_places:
        logger.info("weekly_recap contest_id=%s skipped: unknown sport or paid places", dk_id)
        return None
    # A double-up pays twice the entry to each paid place.
    if not entry_fee or total_prizes is None or abs(2 * entry_fee * paid_places - total_prizes) > 0.01:
        logger.info("weekly_recap contest_id=%s skipped: not a double-up payout", dk_id)
        return None
    return ContestInfo(int(dk_id), sport, name, datetime.datetime.fromisoformat(start), int(paid_places))


def _contest(info: ContestInfo, contest_dir: Path, group: Mapping[str, str]) -> Contest | None:
    rows = read_saved_rows(standings_path(contest_dir, info.dk_id))
    if rows is None:
        return None
    # The feed overwrites the file on each poll, so one saved while games were still on can be what is left.
    if not is_final(parse_entries(rows)):
        logger.info("weekly_recap contest_id=%s skipped: saved standings not final", info.dk_id)
        return None
    try:
        return read_contest(info, rows, group)
    except ValueError:
        logger.warning("weekly_recap contest_id=%s skipped: saved standings unreadable", info.dk_id, exc_info=True)
        return None


def load_week(db_path: Path, contest_dir: Path, week: RecapWeek, group: Mapping[str, str]) -> list[Contest]:
    """The completed contests starting in ``week`` that have final standings and an entry from ``group``."""
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        rows = conn.execute(_QUERY, (COMPLETED_STATUS, week.starting.isoformat(), week.ending.isoformat())).fetchall()
    infos = (info for row in rows if (info := _info(row)))
    return [contest for info in infos if (contest := _contest(info, contest_dir, group))]
