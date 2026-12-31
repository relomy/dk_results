"""The ``upcoming_contests`` of the upcoming goldens, built by the real reads from a seeded contest DB."""

from __future__ import annotations

import datetime
from typing import Any

from dk_results.domain.sport import NBASport
from dk_results.feed.upcoming import upcoming_contests
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.persistence.notification_store import NotificationStore, VipScan
from tests.clock_lock import local_tz

_NOW = datetime.datetime(2026, 10, 4, 12, 0, tzinfo=datetime.UTC)


def _upcoming_section() -> dict[str, dict[str, Any]]:
    """An NBA contest later that day with two VIPs seen entered, read at 7:55 AM Eastern."""
    read_at = datetime.datetime(2026, 10, 4, 7, 55)
    with local_tz("America/New_York"):
        db = ContestDatabase(":memory:")
        db.ensure_schema()
        db.conn.execute(
            "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, "
            "entry_fee, entry_count, max_entry_count) VALUES (300700, 'NBA', 'NBA $25 Double Up', "
            "'2026-10-04 19:00:00', 1, 1000, 100, 25, 0, 1)"
        )
        NotificationStore(db.conn).save_vip_scan(300700, VipScan(("vip_one", "vip_two"), True, 1, read_at, read_at))
        section = upcoming_contests(db, {"NBA": NBASport}, ["NBA"], {}, _NOW)
        db.close()
    return section
