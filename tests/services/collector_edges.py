"""The snapshot_v3 collector edge stubs that cannot be fixtures.

``_FakeDK`` is subclassed at module scope by several collector tests, and the golden
scenario modules (``scenario_*.py``) build ``_FakeContestDB`` outside pytest; neither can reach a
fixture. ``conftest.py`` exposes both as factory fixtures for everything else.
"""

import csv
import datetime
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3 import collector
from dk_results.services.snapshot_v3.ports import SnapshotContestDbPort, SnapshotDkPort, SnapshotSources


SALARY_HEADER = ["Position", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"]
STANDINGS_HEADER = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup", "", "Player", "Pos", "%", "FPTS"]


class _FakeDK:
    """DraftKings edge stub: no network, records the salary path it was handed and the VIP entries it served.

    Serves a salary CSV of ``salary_rows`` (``SALARY_HEADER`` columns), standings CSV rows and, for VIP
    lineups, the Scorecards of each entry key in ``scorecards``.
    """

    def __init__(
        self,
        *,
        detail=None,
        leaderboard=None,
        standings_rows=None,
        scorecards: Mapping[str, list[dict]] = MappingProxyType({}),
        draftables=None,
        draftables_error=None,
        salary_rows: Sequence[list[str]] = (),
    ):
        self._detail = detail or {}
        self._leaderboard = leaderboard if leaderboard is not None else {}
        self.standings_rows = standings_rows if standings_rows is not None else [["header"], ["row"]]
        self._scorecards = scorecards
        self.salary_path = None
        self._draftables = draftables if draftables is not None else {"draftables": [], "competitions": []}
        self._draftables_error = draftables_error
        self.draftables_requests: list[int] = []
        self.salary_rows = list(salary_rows)
        self.entry_requests: list[str] = []

    def get_contest_detail(self, _contest_id):
        return self._detail

    def get_leaderboard(self, contest_id, *, timeout=None):
        return self._leaderboard

    def download_salary_csv(self, sport, draft_group, filename, /):
        with open(filename, "w", newline="", encoding="utf-8") as handle:
            csv.writer(handle).writerows([SALARY_HEADER, *self.salary_rows])
        self.salary_path = filename

    def download_contest_rows(self, contest_id, /, *, timeout=30, cookies_dump_file=None, contest_dir=None):
        return self.standings_rows

    def get_entry(self, draft_group, entry_key, *, timeout=None, session=None):
        self.entry_requests.append(entry_key)
        if entry_key not in self._scorecards:
            raise AssertionError(f"this fake serves no VIP entry {entry_key!r}; pass its scorecards")
        return {"entries": [{"roster": {"scorecards": self._scorecards[entry_key]}}]}

    def clone_auth_to(self, target_session):
        return None

    def get_draftables(self, draft_group, timeout=None):
        self.draftables_requests.append(draft_group)
        if self._draftables_error is not None:
            raise self._draftables_error
        return self._draftables


class _FakeContestDB:
    """In-memory ContestDatabase edge stub serving the snapshot contest DB port: one full row and the candidates."""

    def __init__(
        self, *, by_id: ContestRow | None = None, candidates: list[LiveContestCandidate] | None = None
    ) -> None:
        self._by_id = by_id
        self._candidates = list(candidates or [])
        self.closed = False

    def get_live_contest_candidates(self, _name, entry_fee=None, keyword=None, limit=None):
        return self._candidates

    def get_contest_by_id(self, _contest_id):
        return self._by_id

    def close(self):
        self.closed = True


def patched_global_sources(dk: SnapshotDkPort, contest_db: SnapshotContestDbPort | None) -> SnapshotSources:
    """Transitional until relomy/dk_results#344: sources from the collector globals a test still patches.

    Tests that patch ``collector.SALARY_DIR`` and ``collector.load_vips`` and call the internal collect
    function hand it those values through this; #344 moves them onto ``collect_snapshot`` with ``sources``.
    """
    return SnapshotSources(
        dk=dk,
        contest_db=contest_db,
        now=lambda: datetime.datetime.now(datetime.UTC),
        salary_dir=Path(collector.SALARY_DIR),
        vips=collector.load_vips(),
    )
