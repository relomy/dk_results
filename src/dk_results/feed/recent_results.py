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
``RETRY_WINDOW`` after it completed. After that, standings that are not final are left alone, and a
leaderboard that fails no longer holds the contest back: it is published with the payouts the rules settle.
Payouts come from the DraftKings leaderboard; ``resolve_payouts`` decides what an entry the
leaderboard does not pay is worth. Nothing is guessed: a payout it cannot settle is null.
"""

from __future__ import annotations

import csv
import datetime
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dk_results.contest_fetch import CONTEST_DIR, COOKIES_FILE, ContestFetchPort
from dk_results.domain.sport import Sport
from dk_results.draftkings.leaderboard import leaderboard_cash_cents
from dk_results.feed.object_store import ObjectStore
from dk_results.persistence.completed_contests import completed_after, completed_primary_contest_ids
from dk_results.persistence.contestdatabase import ContestDatabase, ContestRow
from dk_results.services.snapshot_v3.normalize import money_to_cents, to_positions_paid, to_utc_iso

logger = logging.getLogger(__name__)

RECENT_KEY = "results/recent.json"
SCHEMA_VERSION = 1
WINDOW = datetime.timedelta(days=30)
# How long after completing a contest is worth asking DraftKings about again.
RETRY_WINDOW = datetime.timedelta(days=2)
MAX_CONTESTS_PER_RUN = 5
# A contest that fails or is not final stays a candidate, so a run counts its tries apart from its adds: a few
# stuck contests cost a few calls a run but never fill the adds, and so never starve the older contests.
MAX_ATTEMPTS_PER_RUN = 20

_DOUBLE_UP = re.compile(r"double[\s-]?up", re.IGNORECASE)


@dataclass(frozen=True)
class StandingsEntry:
    """One standings row: the entry key DraftKings pays by, name, rank and points (None when blank).

    ``time_remaining`` is 0 when the column is blank and None when it is not a number.
    """

    entry_key: str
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
        rank_text, entry_key, name, time_remaining, points_text = (str(col).strip() for col in row[:5])
        rank = _int_or_none(rank_text)
        if rank is None:
            continue
        remaining = _float_or_none(time_remaining) if time_remaining else 0.0
        entries.append(StandingsEntry(entry_key, name, rank, _float_or_none(points_text), remaining))
    return entries


def is_final(entries: Sequence[StandingsEntry]) -> bool:
    """Whether the standings are final: there are entries and none has time remaining."""
    return bool(entries) and all(entry.time_remaining is not None and entry.time_remaining <= 0 for entry in entries)


def _is_double_up(name: Any) -> bool:
    return bool(_DOUBLE_UP.search(str(name or "")))


def leaderboard_payouts(payload: Mapping[str, Any]) -> dict[str, int]:
    """Cents the leaderboard pays, by entry key; rows that carry no payout are left out."""
    payouts: dict[str, int] = {}
    for row in payload.get("leaderBoard") or []:
        if not isinstance(row, dict):
            continue
        key = str(row.get("entryKey") or "")
        cents = leaderboard_cash_cents(row)
        if key and cents is not None:
            payouts[key] = cents
    return payouts


def resolve_payouts(
    entries: Sequence[StandingsEntry],
    leaderboard: Mapping[str, int],
    *,
    paid_places: int | None,
    prize_pool_cents: int | None,
    double_up: bool,
) -> list[int | None]:
    """Each entry's payout in cents, in ``entries`` order.

    The leaderboard's payout wins. Without one: 0 below the last paid place; the equal share
    (prize pool / paid places) for a paid place in a double-up with no tie across the last paid place;
    otherwise None.
    """
    tied_across_last_paid = (
        paid_places is not None and sum(entry.rank <= paid_places for entry in entries) > paid_places
    )
    share = _equal_share(prize_pool_cents, paid_places) if double_up and not tied_across_last_paid else None
    payouts: list[int | None] = []
    for entry in entries:
        if entry.entry_key in leaderboard:
            payouts.append(leaderboard[entry.entry_key])
        elif paid_places is None:
            payouts.append(None)
        elif entry.rank > paid_places:
            payouts.append(0)
        else:
            payouts.append(share)
    return payouts


def _equal_share(prize_pool_cents: int | None, paid_places: int | None) -> int | None:
    if prize_pool_cents is None or not paid_places:
        return None
    return (prize_pool_cents * 2 + paid_places) // (paid_places * 2)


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


def build_result(
    sport: type[Sport], row: ContestRow, entries: Sequence[StandingsEntry], leaderboard: Mapping[str, int]
) -> RecentContest:
    """The object's record of one finished contest."""
    paid_places = to_positions_paid(row.positions_paid)
    payouts = resolve_payouts(
        entries,
        leaderboard,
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
    """A contest to publish. ``saved`` is its saved standings when final, else None: they must be downloaded.

    ``wait`` is whether DraftKings is still worth waiting for: true for ``RETRY_WINDOW`` after it completed.
    """

    sport: type[Sport]
    row: ContestRow
    saved: list[StandingsEntry] | None
    wait: bool


def _final_or_none(rows: list[list[str]] | None) -> list[StandingsEntry] | None:
    entries = parse_entries(rows) if rows else []
    return entries if is_final(entries) else None


def _payouts(candidate: _Candidate, dk: ContestFetchPort) -> dict[str, int]:
    """The leaderboard's payouts. A failed request raises while the contest can wait, else counts as no payouts."""
    dk_id = int(candidate.row.dk_id)
    try:
        payload = dk.get_leaderboard(dk_id)
    except Exception:
        if candidate.wait:
            raise
        logger.warning("recent_results contest_id=%s published without leaderboard payouts", dk_id, exc_info=True)
        return {}
    return leaderboard_payouts(payload)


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
    return build_result(candidate.sport, candidate.row, entries, _payouts(candidate, dk))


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
            candidate = _Candidate(
                sport, row, saved=_final_or_none(read_saved_rows(path)), wait=str(row.completed_at) > wait_cutoff
            )
            if candidate.saved is not None or candidate.wait:
                found[dk_id] = candidate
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
