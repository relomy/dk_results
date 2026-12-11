"""The snapshot_v3 collector edge stubs that cannot be fixtures.

``_FakeDK`` is subclassed at module scope by several collector tests, and the golden
scenario modules (``scenario_*.py``) build ``_FakeContestDB`` outside pytest; neither can reach a
fixture. ``conftest.py`` exposes both as factory fixtures for everything else.
"""

from dataclasses import replace

from dk_results.persistence.contestdatabase import LiveContestCandidate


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


def _stored_row(row, *, state=None, contract=None, completed_at=None):
    """``row`` as ``ContestDatabase.get_contest_by_id`` returns it, given the stored columns.

    The pinning tests from relomy/dk_results#330 describe the contest DB as stored columns:
    ``state`` is (status, completed) and ``contract`` is (total_prizes, entries, max_entry_count,
    entry_count). The by-ID read carries them on the row; new tests build the full row instead.
    """
    changes = {}
    if state:
        changes["contest_state"], changes["contest_completed"] = state
    if contract:
        changes["prize_pool"], changes["entries"], changes["max_entries_per_user"], _entry_count = contract
    if completed_at is not None:
        changes["completed_at"] = completed_at
    return replace(row, **changes)


class _FakeContestDB:
    """In-memory ContestDatabase edge stub serving the snapshot contest DB port: one row and the candidates.

    ``state``, ``contract`` and ``completed_at`` are folded into ``by_id`` (see ``_stored_row``);
    ``live`` is accepted and unused, since live selection takes the first candidate.
    """

    def __init__(self, *, by_id=None, candidates=None, live=None, state=None, contract=None, completed_at=None):
        del live
        self._by_id = (
            None if by_id is None else _stored_row(by_id, state=state, contract=contract, completed_at=completed_at)
        )
        self._candidates = [
            c if isinstance(c, LiveContestCandidate) else LiveContestCandidate(*c) for c in candidates or []
        ]
        self.closed = False

    def get_live_contest_candidates(self, _name, entry_fee=None, keyword=None, limit=None):
        return self._candidates

    def get_contest_by_id(self, _contest_id):
        return self._by_id

    def close(self):
        self.closed = True
