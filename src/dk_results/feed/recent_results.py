"""Publish the last 30 days of finished contests, with every entry, as ``results/recent.json``.

The published snapshots cannot list a user's finished contests: standings stop at the top 500, a
finished contest is published for 18 hours at most, and nothing says which snapshots hold final
results. ``update_recent_results`` keeps one object that does, after the feed's normal upload step:

1. find each sport's primary contests completed in the window that are not in the object yet and
   have a saved standings file (the CSV the standings download writes);
2. use that file when it is final (no entry has time remaining), else download the standings again;
3. add them (at most ``MAX_CONTESTS_PER_RUN`` a run, from at most ``MAX_ATTEMPTS_PER_RUN`` tries, so a
   backfill never delays the feed), drop contests older than the window, and upload only when
   something changed.

A contest that fails, or whose standings are still not final, is logged and tried again next run, for
``RETRY_WINDOW`` after it completed. After that, standings that are not final are left alone.
Payouts are worked out from the final standings by ``resolve_payouts``, not requested: DraftKings drops a
contest's leaderboard within weeks. A payout the rules do not cover is null.
"""

from __future__ import annotations

import csv
import datetime
import logging
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dk_results.contest_fetch import CONTEST_DIR, COOKIES_FILE, ContestFetchPort
from dk_results.domain.sport import Sport
from dk_results.feed.object_store import ObjectStore
from dk_results.persistence.completed_contests import completed_after, completed_primary_contest_ids
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.services.snapshot_v3.normalize import money_to_cents, to_positions_paid, to_utc_iso

logger = logging.getLogger(__name__)

RECENT_KEY = "results/recent.json"
SCHEMA_VERSION = 1
WINDOW = datetime.timedelta(days=30)
# How long after a contest completes its standings are downloaded again while they are not final.
RETRY_WINDOW = datetime.timedelta(days=2)
MAX_CONTESTS_PER_RUN = 5
# A contest that fails or is not final stays a candidate, so a run counts its tries apart from its adds: a few
# stuck contests cost a few calls a run but never fill the adds, and so never starve the older contests.
MAX_ATTEMPTS_PER_RUN = 20

_DOUBLE_UP = re.compile(r"double[\s-]?up", re.IGNORECASE)


@dataclass(frozen=True)
class StandingsEntry:
    """One standings row: the entry's name, rank and points (None when blank).

    ``time_remaining`` is 0 when the column is blank and None when it is not a number.
    """

    name: str
    rank: int
    points: float | None
    time_remaining: float | None


def standings_path(contest_dir: str | Path, dk_id: int) -> Path:
    """Where the standings download saves a contest's CSV."""
    return Path(contest_dir) / f"contest-standings-{dk_id}.csv"


def read_saved_rows(path: Path) -> list[list[str]] | None:
    """The saved standings CSV's rows; None when the file is missing or unreadable."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as fp:
            return list(csv.reader(fp))
    except (OSError, UnicodeDecodeError, csv.Error):
        return None


def _int_or_none(text: str) -> int | None:
    try:
        return int(text)
    except ValueError:
        return None


def _float_or_none(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


def parse_entries(rows: Iterable[Sequence[str]]) -> list[StandingsEntry]:
    """The standings entries of CSV ``rows`` (header first); player-stat rows and rows with no rank are skipped."""
    entries: list[StandingsEntry] = []
    for row in list(rows)[1:]:
        if len(row) < 6 or all(not str(col).strip() for col in row[:6]):
            continue
        rank_text, _entry_key, name, time_remaining, points_text = (str(col).strip() for col in row[:5])
        rank = _int_or_none(rank_text)
        if rank is None:
            continue
        remaining = _float_or_none(time_remaining) if time_remaining else 0.0
        entries.append(StandingsEntry(name, rank, _float_or_none(points_text), remaining))
    return entries


def is_final(entries: Sequence[StandingsEntry]) -> bool:
    """Whether the standings are final: there are entries and none has time remaining."""
    return bool(entries) and all(entry.time_remaining is not None and entry.time_remaining <= 0 for entry in entries)


def _is_double_up(name: Any) -> bool:
    return bool(_DOUBLE_UP.search(str(name or "")))


def resolve_payouts(
    entries: Sequence[StandingsEntry],
    *,
    paid_places: int | None,
    prize_pool_cents: int | None,
    double_up: bool,
) -> list[int | None]:
    """Each entry's payout in cents, in ``entries`` order.

    0 below the last paid place. In a double-up each paid place is worth the same share of the prize pool, and
    entries tied at a rank split the shares of the paid places they cover; DraftKings hands out a split's
    leftover cents, so a tied payout can be one cent off. A paid place in any other contest is None.
    """
    if paid_places is None:
        return [None] * len(entries)
    tied = Counter(entry.rank for entry in entries)

    def payout(rank: int) -> int | None:
        if rank > paid_places:
            return 0
        if not double_up or prize_pool_cents is None:
            return None
        covered = min(tied[rank], paid_places - rank + 1)
        return _divide_half_up(prize_pool_cents * covered, paid_places * tied[rank])

    return [payout(entry.rank) for entry in entries]


def _divide_half_up(amount: int, by: int) -> int:
    return (amount * 2 + by) // (by * 2)


@dataclass(frozen=True)
class RecentEntry:
    """One entry of a published contest: its standings name, rank, points and payout in cents (None: unsettled)."""

    name: str
    rank: int
    points: float | None
    payout_cents: int | None

    def to_json(self) -> dict[str, Any]:
        return {"name": self.name, "rank": self.rank, "points": self.points, "payout_cents": self.payout_cents}

    @classmethod
    def from_json(cls, body: Mapping[str, Any]) -> RecentEntry:
        return cls(body["name"], body["rank"], body["points"], body["payout_cents"])


@dataclass(frozen=True)
class RecentContest:
    """One finished contest of ``results/recent.json``, the whole field included."""

    contest_id: str
    sport: str
    name: str
    start_time: str | None
    completed_at: str
    entry_fee_cents: int | None
    entry_count: int
    paid_places: int | None
    is_primary: bool
    entries: tuple[RecentEntry, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "contest_id": self.contest_id,
            "sport": self.sport,
            "name": self.name,
            "start_time": self.start_time,
            "completed_at": self.completed_at,
            "entry_fee_cents": self.entry_fee_cents,
            "entry_count": self.entry_count,
            "paid_places": self.paid_places,
            "is_primary": self.is_primary,
            "entries": [entry.to_json() for entry in self.entries],
        }

    @classmethod
    def from_json(cls, body: object) -> RecentContest | None:
        """The contest a stored record describes; None when the record is not one (it is then dropped)."""
        if not isinstance(body, dict):
            return None
        completed_at = body.get("completed_at")
        if not isinstance(completed_at, str) or not completed_at:
            return None
        try:
            return cls(
                contest_id=str(body["contest_id"]),
                sport=body["sport"],
                name=body["name"],
                start_time=body["start_time"],
                completed_at=completed_at,
                entry_fee_cents=body["entry_fee_cents"],
                entry_count=body["entry_count"],
                paid_places=body["paid_places"],
                is_primary=body["is_primary"],
                entries=tuple(RecentEntry.from_json(entry) for entry in body["entries"]),
            )
        except (KeyError, TypeError):
            return None


def build_result(sport: type[Sport], row: ContestRow, entries: Sequence[StandingsEntry]) -> RecentContest:
    """The object's record of one finished contest."""
    paid_places = to_positions_paid(row.positions_paid)
    payouts = resolve_payouts(
        entries,
        paid_places=paid_places,
        prize_pool_cents=money_to_cents(row.prize_pool),
        double_up=_is_double_up(row.name),
    )
    return RecentContest(
        contest_id=str(row.dk_id),
        sport=sport.name,
        name=str(row.name),
        start_time=to_utc_iso(row.start_date),
        completed_at=str(row.completed_at),
        entry_fee_cents=money_to_cents(row.entry_fee),
        entry_count=len(entries),
        paid_places=paid_places,
        is_primary=True,
        entries=tuple(
            RecentEntry(entry.name, entry.rank, entry.points, payout)
            for entry, payout in zip(entries, payouts, strict=True)
        ),
    )


@dataclass(frozen=True)
class _Candidate:
    """A contest to publish. ``saved`` is its saved standings when final, else None: they must be downloaded."""

    sport: type[Sport]
    row: ContestRow
    saved: list[StandingsEntry] | None


def _final_or_none(rows: list[list[str]] | None) -> list[StandingsEntry] | None:
    entries = parse_entries(rows) if rows else []
    return entries if is_final(entries) else None


def _result_for(candidate: _Candidate, dk: ContestFetchPort, contest_dir: str) -> RecentContest | None:
    dk_id = int(candidate.row.dk_id)
    entries = candidate.saved
    if entries is None:
        entries = _final_or_none(
            dk.download_contest_rows(dk_id, timeout=30, cookies_dump_file=COOKIES_FILE, contest_dir=contest_dir)
        )
    if entries is None:
        logger.info("recent_results contest_id=%s skipped: standings not final", dk_id)
        return None
    return build_result(candidate.sport, candidate.row, entries)


def _stored_contests(store: ObjectStore) -> tuple[list[RecentContest], int]:
    """The contests the object holds, and how many of its records were not contests (those are dropped)."""
    body = store.get_json(RECENT_KEY)
    records = body.get("contests") if isinstance(body, dict) else None
    if not isinstance(records, list):
        if body is not None:
            logger.warning("recent_results %s unreadable; rebuilding it", RECENT_KEY)
        return [], 0
    contests = [contest for record in records if (contest := RecentContest.from_json(record)) is not None]
    return contests, len(records) - len(contests)


def _candidates(
    contest_db: ContestDatabase,
    sports: Sequence[type[Sport]],
    known: set[str],
    now: datetime.datetime,
    contest_dir: str,
) -> list[_Candidate]:
    """Primary contests completed in the window, with a saved standings file, not yet in the object; newest first.

    One whose saved file is not final is left out once it is no longer worth waiting for, so it costs no attempt.
    """
    cutoff, wait_cutoff = completed_after(now, WINDOW), completed_after(now, RETRY_WINDOW)
    found: dict[int, _Candidate] = {}
    for sport in sports:
        for dk_id in completed_primary_contest_ids(contest_db.conn, sport, cutoff):
            path = standings_path(contest_dir, dk_id)
            if str(dk_id) in known or dk_id in found or not path.is_file():
                continue
            row = contest_db.get_contest_by_id(dk_id)
            if row is None:
                continue
            saved = _final_or_none(read_saved_rows(path))
            if saved is not None or str(row.completed_at) > wait_cutoff:
                found[dk_id] = _Candidate(sport, row, saved)
    return sorted(found.values(), key=lambda c: (str(c.row.completed_at), int(c.row.dk_id)), reverse=True)


def _add_results(
    candidates: Sequence[_Candidate], dk: ContestFetchPort, contest_dir: str, limit: int
) -> list[RecentContest]:
    """The results of the candidates that finish, newest first, until ``limit`` are added; a failure is logged."""
    added: list[RecentContest] = []
    for candidate in candidates:
        if len(added) >= limit:
            break
        try:
            result = _result_for(candidate, dk, contest_dir)
        except Exception:
            logger.exception("recent_results contest_id=%s failed; it is tried again next run", candidate.row.dk_id)
            continue
        if result is not None:
            added.append(result)
    return added


def update_recent_results(
    store: ObjectStore,
    dk: ContestFetchPort,
    contest_db: ContestDatabase,
    sports: Mapping[str, type[Sport]],
    sport_names: Sequence[str],
    now: datetime.datetime,
    *,
    contest_dir: str = CONTEST_DIR,
    limit: int = MAX_CONTESTS_PER_RUN,
    max_attempts: int = MAX_ATTEMPTS_PER_RUN,
) -> bool:
    """Bring ``results/recent.json`` up to date; True when it was uploaded.

    A run adds at most ``limit`` contests and tries at most ``max_attempts``, newest first. A contest that
    fails, or whose standings are not final, is logged and left for the next run; it takes an attempt, not an add.
    The module docstring says how long that goes on.
    """
    cutoff = completed_after(now, WINDOW)
    stored, unreadable = _stored_contests(store)
    kept = [contest for contest in stored if contest.completed_at > cutoff]
    known = {contest.contest_id for contest in kept}
    candidates = _candidates(contest_db, [sports[name] for name in sport_names], known, now, contest_dir)[:max_attempts]
    added = _add_results(candidates, dk, contest_dir, limit)
    dropped = unreadable + len(stored) - len(kept)
    if not added and not dropped:
        return False
    contests = sorted([*kept, *added], key=lambda contest: (contest.completed_at, contest.contest_id), reverse=True)
    store.put_json(
        RECENT_KEY, {"schema_version": SCHEMA_VERSION, "contests": [contest.to_json() for contest in contests]}
    )
    logger.info("recent_results uploaded added=%d dropped=%d total=%d", len(added), dropped, len(contests))
    return True
