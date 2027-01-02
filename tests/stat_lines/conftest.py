"""A live NFL contest with 4 VIPs and other entries, and a fake DraftKings that counts lineup requests."""

from __future__ import annotations

import csv
import datetime
import io
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

import pytest
import requests

from dk_results.contest_fetch import FetchedContest, fetch_contest
from dk_results.domain.sport import NFLSport
from dk_results.persistence.contestdatabase import ContestRow
from dk_results.stat_lines import StatLines

START = datetime.datetime(2026, 10, 4, 18, 0, tzinfo=datetime.UTC)
VIPS = ("Vip1", "Vip2", "Vip3", "Vip4")
VIP_PLAYER = "Held Passer"
CONTEST_ID = 123


class _Response:
    status_code = 400


class PairRejected(requests.HTTPError):
    def __init__(self) -> None:
        super().__init__("400 for url: https://example.invalid/entries/7/9000,9001", response=_Response())


class Contest:
    """The VIPs all hold ``VIP_PLAYER``; each other entry holds that player and one of its own.

    ``others`` maps entry key to that entry's own player; ownership is ``owned`` percent, 5 by default.
    """

    def __init__(self, others: int = 13) -> None:
        self.others = {str(2000 + i): f"Bench Runner{i:02d}" for i in range(others)}
        self.owned: dict[str, float] = {}
        self.vip_stats = "1 PaTD"
        # Game info by player name; ``In Progress`` for the rest.
        self.statuses: dict[str, str] = {}
        self.reject_pairs: Exception | None = None
        self.pair_answers: dict[str, Any] | None = None
        self.fail_keys: set[str] = set()
        # Non-VIP entries as (entry key, its players), in place of those built from ``others``.
        self.lineups: dict[str, list[str]] = {}
        # Each request as the entry keys it asked for.
        self.asked: list[tuple[str, ...]] = []
        self.vip_keys = [str(1000 + i) for i in range(len(VIPS))]

    # ── DraftKings ────────────────────────────────────────────────────────────

    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["Position", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"])
        for index, name in enumerate([VIP_PLAYER, *self.others.values()]):
            writer.writerow(["RB", name, 500 + index, "RB", 5000, self.statuses.get(name, "In Progress"), "NE"])
        Path(filename).write_text(out.getvalue(), encoding="utf-8")

    def download_contest_rows(self, *_args: Any, **_kwargs: Any) -> list[list[str]]:
        lineups = [(key, name, f"RB {VIP_PLAYER}") for key, name in zip(self.vip_keys, VIPS, strict=False)]
        if self.lineups:
            lineups += [(key, f"rando{key}", " ".join(f"RB {p}" for p in ps)) for key, ps in self.lineups.items()]
        else:
            lineups += [(key, f"rando{key}", f"RB {VIP_PLAYER} FLEX {p}") for key, p in self.others.items()]
        rows = [["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"]]
        rows += [[str(i), key, name, "30", "10", lineup] for i, (key, name, lineup) in enumerate(lineups, start=1)]
        for player in [VIP_PLAYER, *self.others.values()]:
            rows.append(["", "", "", "", "", "", "", player, "RB", f"{self.owned.get(player, 5.0)}%", "3"])
        return rows

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        return {"leaderBoard": []}

    def get_draftables(self, draft_group: int) -> dict[str, Any]:
        return {"draftables": [], "competitions": []}

    def get_contest_detail(self, dk_id: int) -> dict[str, Any]:
        raise AssertionError("the contest is in the DB")

    def _entry(self, key: str) -> dict[str, Any]:
        players = [VIP_PLAYER, *([self.others[key]] if key in self.others else [])]
        scorecards = [
            {
                "draftableId": 900 + index,
                "displayName": player,
                "rosterPosition": "RB",
                "statsDescription": self.vip_stats if player == VIP_PLAYER else f"stats of {player}",
                "projection": {},
            }
            for index, player in enumerate(players)
        ]
        return {"entryKey": key, "userName": f"user-{key}", "roster": {"scorecards": scorecards}}

    def get_entry(self, draft_group: int, entry_key: str, **_kwargs: Any) -> dict[str, Any]:
        self.asked.append((entry_key,))
        if entry_key in self.fail_keys:
            raise requests.Timeout("timed out")
        return {"entries": [self._entry(entry_key)]}

    def get_entries(self, draft_group: int, entry_keys: Sequence[str], **_kwargs: Any) -> dict[str, Any]:
        self.asked.append(tuple(entry_keys))
        if self.reject_pairs is not None:
            raise self.reject_pairs
        if self.fail_keys & set(entry_keys):
            raise requests.Timeout("timed out")
        if self.pair_answers is not None:
            return self.pair_answers
        return {"entries": [self._entry(key) for key in reversed(entry_keys)]}

    def clone_auth_to(self, target_session: requests.Session) -> None:
        pass

    # ── Helpers ───────────────────────────────────────────────────────────────

    def extra_requests(self) -> list[tuple[str, ...]]:
        return [keys for keys in self.asked if set(keys) - set(self.vip_keys)]


@pytest.fixture
def contest() -> Contest:
    return Contest()


@pytest.fixture
def make_contest() -> type[Contest]:
    return Contest


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    return tmp_path / "stat_lines"


@pytest.fixture
def pair_rejected() -> PairRejected:
    return PairRejected()


def _row(contest_id: int) -> ContestRow:
    return ContestRow(
        dk_id=contest_id,
        name="NFL Double Up",
        draft_group=7,
        positions_paid=2,
        start_date="2026-10-04 13:00:00",
        entry_fee=25,
        entries=20,
        max_entries_per_user=1,
        prize_pool=100,
        contest_state="live",
        contest_completed=0,
    )


@pytest.fixture
def run(tmp_path: Path, state_dir: Path):
    """``run(contest, minute, ...)``: one snapshot-job fetch ``minute`` minutes in.

    ``completed`` fetches it as a completed contest; ``lines`` shares one run's ``StatLines`` between contests.
    """

    def fetch(
        dk: Contest,
        minute: float,
        *,
        extras: bool = True,
        stat_lines: bool = True,
        completed: bool = False,
        contest_id: int = CONTEST_ID,
        lines: StatLines | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> FetchedContest:
        if lines is None and stat_lines:
            lines = StatLines(state_dir, extras_enabled=extras, monotonic=monotonic)
        if lines is not None and completed:
            lines = lines.completed_fills(dk)
        return fetch_contest(
            NFLSport,
            _row(contest_id),
            dk=dk,
            salary_dir=tmp_path,
            now=START + datetime.timedelta(minutes=minute),
            vips=VIPS,
            contest_dir=str(tmp_path),
            stat_lines=lines,
        )

    return fetch
