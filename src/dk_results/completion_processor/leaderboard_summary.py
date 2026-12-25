"""The VIP facts a soft-finish reports, read from one final leaderboard.

The leaderboard decides who cashed. DraftKings may return only part of the field, so the last
standings poll (the whole field, but possibly older) says which other VIPs entered. A fact the two
cannot support is left out of the summary rather than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import TYPE_CHECKING, Any

from dk_results.discord_announcements import CashedVip, MissedVip, SoftFinishSummary
from dk_results.draftkings.leaderboard import leaderboard_cash_cents
from dk_results.notifications.vip_presence import vip_key

if TYPE_CHECKING:
    from dk_results.persistence.contestdatabase import StandingsCashSnapshot


def to_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None


def to_score(value: Any) -> Decimal | None:
    """A fantasy score to the cent, rounding half up."""
    parsed = to_decimal(value)
    return None if parsed is None else parsed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class _Entry:
    """One leaderboard row."""

    name: str
    rank: int | None
    score: Decimal | None
    cash_cents: int


def _entries(payload: dict[str, Any]) -> list[_Entry]:
    """The leaderboard's rows, each contest entry once."""
    entries: list[_Entry] = []
    seen: set[str] = set()
    for row in payload.get("leaderBoard", []):
        entry_key = str(row.get("entryKey") or "")
        if entry_key and entry_key in seen:
            continue
        seen.add(entry_key)
        entries.append(
            _Entry(
                name=str(row.get("userName") or "").strip(),
                rank=_rank(row),
                score=to_score(row.get("fantasyPoints")),
                cash_cents=leaderboard_cash_cents(row) or 0,
            )
        )
    return entries


def _rank(row: dict[str, Any]) -> int | None:
    rank = row.get("rank")
    return rank if type(rank) is int else None


def _vip_keys(names: list[str]) -> set[str]:
    return {vip_key(name) for name in names if vip_key(name)}


def _group_by_vip(entries: list[_Entry], vip_keys: set[str]) -> dict[str, list[_Entry]]:
    grouped: dict[str, list[_Entry]] = {}
    for entry in entries:
        key = vip_key(entry.name)
        if key and key in vip_keys:
            grouped.setdefault(key, []).append(entry)
    return grouped


def _has_no_gaps(entries: list[_Entry]) -> bool:
    """Whether the rows run from rank 1 with none skipped: a rank past its position means a missing row."""
    ranks = sorted(entry.rank for entry in entries if entry.rank is not None)
    return len(ranks) == len(entries) and all(rank <= position for position, rank in enumerate(ranks, start=1))


def _is_whole_field(entries: list[_Entry], field_size: int | None) -> bool:
    return field_size is not None and len(entries) >= field_size and _has_no_gaps(entries)


def _shows_every_paid_row(entries: list[_Entry], last_paid_rank: int | None) -> bool:
    """Whether the rows run past the last paid rank (ties at that rank may continue unseen)."""
    if last_paid_rank is None or not _has_no_gaps(entries):
        return False
    return any(entry.rank is not None and entry.rank > last_paid_rank for entry in entries)


def _best_score(scores: list[Decimal | None]) -> Decimal | None:
    return max((score for score in scores if score is not None), default=None)


def _cashed_vip(entries: list[_Entry], cash_line: Decimal) -> CashedVip | None:
    cashed = [entry for entry in entries if entry.cash_cents > 0]
    if not cashed:
        return None
    best = min(cashed, key=lambda entry: (entry.rank is None, entry.rank or 0))
    return CashedVip(
        name=best.name,
        rank=best.rank,
        score=best.score,
        margin=None if best.score is None else best.score - cash_line,
        payout_cents=best.cash_cents,
        more_cashed=len(cashed) - 1,
        total_cents=sum(entry.cash_cents for entry in cashed),
    )


def _by_rank(vip: CashedVip) -> tuple[bool, int, str]:
    return vip.rank is None, vip.rank or 0, vip.name.lower()


@dataclass(frozen=True)
class _Poll:
    """The VIPs in the last standings poll, by key: display name and best score."""

    cash_line: Decimal | None
    vips: dict[str, tuple[str, Decimal | None]]

    def is_final(self, on_board: dict[str, list[_Entry]], cash_line: Decimal) -> bool:
        """Whether the poll's scores agree with the final leaderboard wherever both have one."""
        return self.cash_line == cash_line and all(
            self.vips[key][1] == _best_score([entry.score for entry in entries])
            for key, entries in on_board.items()
            if key in self.vips
        )


def _read_poll(snapshot: StandingsCashSnapshot | None, vip_keys: set[str]) -> _Poll | None:
    """The poll, or ``None`` while it has no cash line: its VIP rows are cleared then, not empty."""
    if snapshot is None or snapshot.cash_line[0] is None:
        return None
    vips: dict[str, tuple[str, Decimal | None]] = {}
    for status in snapshot.vip_statuses:
        key = vip_key(status.vip_name)
        if key not in vip_keys:
            continue
        name, best = vips.get(key, (status.vip_name, None))
        vips[key] = (name, _best_score([best, to_score(status.points)]))
    return _Poll(cash_line=to_score(snapshot.cash_line[1]), vips=vips)


type _VipScores = dict[str, tuple[str, Decimal | None]]
"""Display name and best score of each VIP who entered, by VIP key."""


def _entered_vips(on_board: dict[str, list[_Entry]], poll: _Poll | None, cash_line: Decimal) -> _VipScores:
    """Every VIP on the leaderboard or in the poll; a stale poll gives a name without a score."""
    entered = {
        key: (entries[0].name, _best_score([entry.score for entry in entries])) for key, entries in on_board.items()
    }
    if poll is not None:
        poll_is_final = poll.is_final(on_board, cash_line)
        for key, (name, score) in poll.vips.items():
            entered.setdefault(key, (name, score if poll_is_final else None))
    return entered


def _missed_vips(entered: _VipScores, cashed_keys: set[str], cash_line: Decimal) -> tuple[MissedVip, ...]:
    """VIPs who entered and did not cash, closest first.

    At or over the line without cash is a non-cash prize (a ticket), not a miss.
    """
    missed = [
        MissedVip(name=name, margin=None if score is None else score - cash_line)
        for key, (name, score) in entered.items()
        if key not in cashed_keys and (score is None or score < cash_line)
    ]
    return tuple(sorted(missed, key=lambda vip: (vip.margin is None, -(vip.margin or 0), vip.name.lower())))


def summarize_leaderboard(
    payload: dict[str, Any],
    *,
    top_score: str,
    cashing_score: str,
    vips: list[str],
    places_paid: int | None,
    entries: int | None,
    poll: StandingsCashSnapshot | None,
) -> SoftFinishSummary:
    """Summarize a soft-finish-eligible leaderboard ``payload`` for the tracked VIPs."""
    rows = _entries(payload)
    vip_keys = _vip_keys(vips)
    on_board = _group_by_vip(rows, vip_keys)
    cash_line = Decimal(cashing_score)
    cashed = {key: vip for key, own in on_board.items() if (vip := _cashed_vip(own, cash_line)) is not None}

    whole_field = _is_whole_field(rows, entries)
    complete = whole_field or _shows_every_paid_row(rows, _rank(payload["lastWinningEntry"]))

    standings = _read_poll(poll, vip_keys)
    # Only then is a VIP missing from the paid rows known to have entered and missed.
    knows_misses = complete and (whole_field or standings is not None)
    entered = _entered_vips(on_board, standings, cash_line) if knows_misses else {}
    return SoftFinishSummary(
        top_score=top_score,
        cashing_score=cashing_score,
        cashed=tuple(sorted(cashed.values(), key=_by_rank)),
        cashed_may_be_incomplete=not complete,
        vips_entered=len(entered) if knows_misses else None,
        missed=_missed_vips(entered, set(cashed), cash_line),
        places_paid=places_paid,
        entries=entries,
    )
