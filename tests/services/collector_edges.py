"""The snapshot_v3 collector edge stubs that cannot be fixtures.

``_FakeDK`` is subclassed at module scope by several collector tests, and the golden
scenario modules (``scenario_*.py``) build ``_FakeContestDB`` outside pytest; neither can reach a
fixture. ``conftest.py`` exposes both as factory fixtures for everything else.
"""

from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from typing import Any
from unittest.mock import patch

from dk_results.persistence.contestdatabase import ContestRow, LiveContestCandidate
from dk_results.services.snapshot_v3 import collector


class _FakeDK:
    """DraftKings edge stub: no network, records the salary path it was handed."""

    def __init__(self, *, detail=None, leaderboard=None, standings_rows=None, draftables=None, draftables_error=None):
        self._detail = detail or {}
        self._leaderboard = leaderboard if leaderboard is not None else {}
        self.standings_rows = standings_rows if standings_rows is not None else [["header"], ["row"]]
        self.salary_path = None
        self._draftables = draftables if draftables is not None else {"draftables": [], "competitions": []}
        self._draftables_error = draftables_error
        self.draftables_requests: list[int] = []

    def get_contest_detail(self, _contest_id):
        return self._detail

    def get_leaderboard(self, contest_id, *, timeout=None):
        return self._leaderboard

    def download_salary_csv(self, sport, draft_group, filename, /):
        with open(filename, "w", newline="", encoding="utf-8") as handle:
            handle.write("Position,Name+ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame\n")
        self.salary_path = filename

    def download_contest_rows(self, contest_id, /, *, timeout=30, cookies_dump_file=None, contest_dir=None):
        return self.standings_rows

    def get_entry(self, draft_group, entry_key, *, timeout=None, session=None):
        raise AssertionError("this fake serves no VIP entries; use a subclass that does")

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


@contextmanager
def patched_collector(
    *,
    dk: Any,
    make_contest_db: Callable[[], Any],
    salary_dir: str,
    load_vips: Callable[[], list] = list,
    **patches: Any,
) -> Generator[None]:
    """Inject ``dk`` and a fresh contest DB into every ``collector._collect_source_snapshot`` call.

    Patches ``collector.SALARY_DIR``, ``collector.load_vips`` and any extra ``patches`` (by collector attribute
    name) for the duration of the block. ``make_contest_db`` runs once per collect call, as the scenarios did.
    """
    with ExitStack() as stack:
        stack.enter_context(patch.object(collector, "SALARY_DIR", salary_dir))
        stack.enter_context(patch.object(collector, "load_vips", load_vips))
        for name, value in patches.items():
            stack.enter_context(patch.object(collector, name, value))
        real_collect = collector._collect_source_snapshot
        stack.enter_context(
            patch.object(
                collector,
                "_collect_source_snapshot",
                lambda **kwargs: real_collect(dk=dk, contest_db=make_contest_db(), **kwargs),
            )
        )
        yield
