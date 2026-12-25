"""Bonus announcement aggregation, dedupe, and webhook delivery."""

from __future__ import annotations

import datetime
import logging
import sqlite3
import time
from dataclasses import dataclass
from typing import Any, Protocol

from dk_results import clock
from dk_results.discord_announcements import build_bonus_achievement_announcement, escape_name
from dk_results.domain.bonus_rules import parse_bonus_counts
from dk_results.domain.lineup import normalize_name

# NFL and CFB share DraftKings classic football scoring bonuses (100+ yard
# rushing/receiving, 300+ yard passing), so the same bonus meta applies to both.
_FOOTBALL_BONUS_META: dict[str, dict[str, Any]] = {
    "100YdRec": {
        "label": "100+ yard receiving game",
        "action": "recorded a 100+ yard receiving game",
        "points": 3,
        "count_mode": "binary",
    },
    "100YdRush": {
        "label": "100+ yard rushing game",
        "action": "recorded a 100+ yard rushing game",
        "points": 3,
        "count_mode": "binary",
    },
    "300YdPass": {
        "label": "300+ yard passing game",
        "action": "recorded a 300+ yard passing game",
        "points": 3,
        "count_mode": "binary",
    },
}

BONUS_META: dict[str, dict[str, dict[str, Any]]] = {
    "GOLF": {
        "EAG": {
            "label": "eagle",
            "action": "recorded an eagle",
            "points": 8,
            "count_mode": "incremental",
        },
        "BOFR": {
            "label": "bogey-free round",
            "action": "recorded a bogey-free round",
            "points": 3,
            "count_mode": "incremental",
        },
        "BIR3+": {
            "label": "birdie streak",
            "action": "recorded a birdie streak",
            "points": 3,
            "count_mode": "incremental",
        },
    },
    "NBA": {
        "DDbl": {
            "label": "double-double",
            "action": "achieved a double-double",
            "points": 1.5,
            "count_mode": "binary",
        },
        "TDbl": {
            "label": "triple-double",
            "action": "achieved a triple-double",
            "points": 3,
            "count_mode": "binary",
        },
    },
    "MLB": {
        "HR": {
            "label": "home run",
            "action": "hit a home run",
            "points": 10,
            "count_mode": "incremental",
        },
    },
    "SOC": {
        "G": {
            "label": "goal",
            "action": "scored a goal",
            "points": 8,
            "count_mode": "incremental",
        },
    },
    "NFL": _FOOTBALL_BONUS_META,
    "CFB": _FOOTBALL_BONUS_META,
}


@dataclass
class BonusCandidate:
    display_name: str
    normalized_player_name: str
    bonus_code: str
    new_count: int
    max_ownership: float
    vip_users: list[str]


@dataclass(frozen=True)
class _BonusKey:
    contest_id: int
    sport: str
    normalized_player_name: str
    bonus_code: str


@dataclass(frozen=True)
class _CandidateOutcome:
    persisted_announcements: int = 0
    webhook_messages: int = 0
    send_failures: int = 0
    db_failures: int = 0
    cas_skips: int = 0


class _BonusSender(Protocol):
    def send_message(self, message: str) -> None: ...


class _BonusStateStore(Protocol):
    def create_table(self) -> None: ...

    def load_count(self, key: _BonusKey) -> int: ...

    def ensure_row(self, key: _BonusKey, now: datetime.datetime) -> None: ...

    def compare_and_set(self, key: _BonusKey, old_count: int, new_count: int, now: datetime.datetime) -> bool: ...

    def commit(self) -> None: ...


class _SqliteBonusStateStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def create_table(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bonus_announcements (
                contest_id INTEGER NOT NULL,
                sport TEXT NOT NULL,
                normalized_player_name TEXT NOT NULL,
                bonus_code TEXT NOT NULL,
                last_announced_count INTEGER NOT NULL DEFAULT 0,
                updated_at datetime NOT NULL DEFAULT (datetime('now', 'localtime'))
            );
            """
        )
        self._conn.execute(
            """
            CREATE UNIQUE INDEX IF NOT EXISTS bonus_announcements_unique_key
            ON bonus_announcements (contest_id, sport, normalized_player_name, bonus_code);
            """
        )

    def load_count(self, key: _BonusKey) -> int:
        row = self._conn.execute(
            """
            SELECT last_announced_count
            FROM bonus_announcements
            WHERE contest_id=? AND sport=? AND normalized_player_name=? AND bonus_code=?
            """,
            (key.contest_id, key.sport, key.normalized_player_name, key.bonus_code),
        ).fetchone()
        return int(row[0]) if row else 0

    def ensure_row(self, key: _BonusKey, now: datetime.datetime) -> None:
        self._conn.execute(
            """
            INSERT INTO bonus_announcements (
                contest_id, sport, normalized_player_name, bonus_code, last_announced_count, updated_at
            )
            VALUES (?, ?, ?, ?, 0, ?)
            ON CONFLICT (contest_id, sport, normalized_player_name, bonus_code) DO NOTHING
            """,
            (key.contest_id, key.sport, key.normalized_player_name, key.bonus_code, clock.local_stamp(now)),
        )

    def compare_and_set(self, key: _BonusKey, old_count: int, new_count: int, now: datetime.datetime) -> bool:
        cur = self._conn.execute(
            """
            UPDATE bonus_announcements
            SET last_announced_count=?, updated_at=?
            WHERE contest_id=? AND sport=? AND normalized_player_name=? AND bonus_code=?
              AND last_announced_count=?
            """,
            (
                new_count,
                clock.local_stamp(now),
                key.contest_id,
                key.sport,
                key.normalized_player_name,
                key.bonus_code,
                old_count,
            ),
        )
        return cur.rowcount > 0

    def commit(self) -> None:
        self._conn.commit()


def _format_vip_users(vip_users: list[str], limit: int = 5) -> str:
    sorted_users = sorted(vip_users, key=str.lower)
    shown = sorted_users[:limit]
    remaining = len(sorted_users) - len(shown)
    user_list = ", ".join(shown)
    if remaining > 0:
        return f"{user_list} +{remaining} more"
    return user_list


def _format_points(points: float) -> str:
    if int(points) == points:
        return str(int(points))
    return f"{points:.1f}".rstrip("0").rstrip(".")


def _format_ownership(ownership: float) -> str:
    return f"{ownership * 100:.1f}%"


def _get_bonus_meta(sport: str, bonus_code: str) -> dict[str, Any]:
    return BONUS_META.get(sport, {}).get(
        bonus_code,
        {
            "label": bonus_code,
            "action": f"recorded a {bonus_code}",
            "points": 0,
            "count_mode": "incremental",
        },
    )


def _format_message(sport: str, candidate: BonusCandidate, announced_count: int) -> str:
    meta = _get_bonus_meta(sport, candidate.bonus_code)
    vip_part = escape_name(_format_vip_users(candidate.vip_users))
    ownership = _format_ownership(candidate.max_ownership)
    points = float(meta["points"])
    points_text = f"+{_format_points(points)} pts"
    if meta["count_mode"] == "incremental" and announced_count > 1:
        total_points = points * announced_count
        points_text = f"{points_text}, {_format_points(total_points)} total bonus pts"
    action = meta["action"]
    headline = f"{candidate.display_name} ({ownership}) {action} ({points_text}) (VIPs: {vip_part})"
    return build_bonus_achievement_announcement(sport, headline)


def _parse_player_ownership(player: dict[str, Any]) -> float:
    try:
        ownership = float(player.get("ownership", 0))
    except (TypeError, ValueError):
        ownership = 0.0
    return max(0.0, min(1.0, ownership))


def _merge_bonus_candidate(
    grouped: dict[tuple[str, str], dict[str, Any]],
    key: tuple[str, str],
    *,
    display_name: str,
    normalized_name: str,
    count: int,
    ownership: float,
    vip_name: str,
) -> None:
    if key not in grouped:
        grouped[key] = {"display_names": set(), "count": count, "max_ownership": ownership, "vips": set()}
    grouped[key]["display_names"].add(display_name or normalized_name)
    grouped[key]["count"] = max(grouped[key]["count"], count)
    grouped[key]["max_ownership"] = max(grouped[key]["max_ownership"], ownership)
    if vip_name:
        grouped[key]["vips"].add(vip_name)


def _collect_player_bonuses(
    sport: str, vip_name: str, player: dict[str, Any], grouped: dict[tuple[str, str], dict[str, Any]]
) -> None:
    display_name = str(player.get("name", "")).strip()
    normalized_name = normalize_name(display_name)
    if not normalized_name:
        return
    ownership = _parse_player_ownership(player)
    bonus_counts = parse_bonus_counts(sport, str(player.get("stats", "")))
    for bonus_code, count in bonus_counts.items():
        if count <= 0:
            continue
        _merge_bonus_candidate(
            grouped,
            (normalized_name, bonus_code),
            display_name=display_name,
            normalized_name=normalized_name,
            count=count,
            ownership=ownership,
            vip_name=vip_name,
        )


def _build_bonus_candidate(normalized_name: str, bonus_code: str, data: dict[str, Any]) -> BonusCandidate:
    canonical_display_name = min(data["display_names"], key=str.lower)
    return BonusCandidate(
        display_name=canonical_display_name,
        normalized_player_name=normalized_name,
        bonus_code=bonus_code,
        new_count=int(data["count"]),
        max_ownership=float(data["max_ownership"]),
        vip_users=sorted(data["vips"], key=str.lower),
    )


def _collect_candidates(sport: str, vip_lineups: list[dict[str, Any]]) -> list[BonusCandidate]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for vip_lineup in vip_lineups:
        vip_name = str(vip_lineup.get("user", "")).strip()
        for player in vip_lineup.get("players", []):
            _collect_player_bonuses(sport, vip_name, player, grouped)
    return [
        _build_bonus_candidate(normalized_name, bonus_code, data)
        for (normalized_name, bonus_code), data in sorted(grouped.items())
    ]


def _announce_candidate(
    *,
    state_store: _BonusStateStore,
    sender: _BonusSender,
    sport: str,
    contest_id: int,
    candidate: BonusCandidate,
    now: datetime.datetime,
    logger: logging.Logger | None = None,
) -> _CandidateOutcome:
    log = logger or logging.getLogger(__name__)
    key = _BonusKey(
        contest_id=contest_id,
        sport=sport,
        normalized_player_name=candidate.normalized_player_name,
        bonus_code=candidate.bonus_code,
    )
    old_count = state_store.load_count(key)
    new_count = candidate.new_count
    if new_count <= old_count:
        return _CandidateOutcome()

    meta = _get_bonus_meta(sport, candidate.bonus_code)
    if meta["count_mode"] == "binary":
        counts_to_announce = [1]
    else:
        counts_to_announce = list(range(old_count + 1, new_count + 1))
    log.debug(
        "VIP bonus transition: sport=%s contest_id=%s player=%s bonus=%s old_count=%d new_count=%d messages_to_send=%d",
        sport,
        contest_id,
        candidate.normalized_player_name,
        candidate.bonus_code,
        old_count,
        new_count,
        len(counts_to_announce),
    )

    try:
        for count_value in counts_to_announce:
            sender.send_message(_format_message(sport, candidate, count_value))
    except Exception:
        log.exception(
            "Failed to send bonus announcement for %s %s in contest %s",
            candidate.normalized_player_name,
            candidate.bonus_code,
            contest_id,
        )
        return _CandidateOutcome(send_failures=1)

    webhook_messages = len(counts_to_announce)
    try:
        state_store.ensure_row(key, now)
        updated = state_store.compare_and_set(key, old_count, new_count, now)
        state_store.commit()
        if not updated:
            log.debug(
                "Skipping DB advance for %s %s in contest %s; count changed in another run.",
                candidate.normalized_player_name,
                candidate.bonus_code,
                contest_id,
            )
            return _CandidateOutcome(webhook_messages=webhook_messages, cas_skips=1)
    except sqlite3.Error:
        log.exception(
            "Failed to persist bonus announcement for %s %s in contest %s",
            candidate.normalized_player_name,
            candidate.bonus_code,
            contest_id,
        )
        return _CandidateOutcome(webhook_messages=webhook_messages, db_failures=1)

    return _CandidateOutcome(
        persisted_announcements=webhook_messages,
        webhook_messages=webhook_messages,
    )


def announce_vip_bonuses(
    *,
    conn: sqlite3.Connection,
    sport: str,
    contest_id: int,
    vip_lineups: list[dict[str, Any]],
    sender: _BonusSender | None,
    now: datetime.datetime,
    logger: logging.Logger | None = None,
) -> int:
    """Announce newly observed bonus opportunities for VIP lineups."""
    log = logger or logging.getLogger(__name__)
    if not sender or not vip_lineups:
        return 0

    started_at = time.monotonic()
    log.info(
        "vip_bonus_start sport=%s contest_id=%s vip_lineups=%d",
        sport,
        contest_id,
        len(vip_lineups),
    )

    state_store = _SqliteBonusStateStore(conn)
    state_store.create_table()
    candidates = _collect_candidates(sport, vip_lineups)
    if not candidates:
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        log.info(
            "vip_bonus_complete sport=%s contest_id=%s "
            "candidates=0 persisted=0 webhook_messages=0 send_failures=0 "
            "db_failures=0 cas_skips=0 elapsed_ms=%d",
            sport,
            contest_id,
            elapsed_ms,
        )
        return 0

    by_bonus: dict[str, int] = {}
    for candidate in candidates:
        by_bonus[candidate.bonus_code] = by_bonus.get(candidate.bonus_code, 0) + 1
    by_bonus_fmt = ",".join(f"{k}:{v}" for k, v in sorted(by_bonus.items()))
    log.debug(
        "vip_bonus_candidates sport=%s contest_id=%s candidates=%d by_bonus=%s",
        sport,
        contest_id,
        len(candidates),
        by_bonus_fmt,
    )

    persisted_announcements = 0
    webhook_messages = 0
    send_failures = 0
    db_failures = 0
    cas_skips = 0
    for candidate in candidates:
        outcome = _announce_candidate(
            state_store=state_store,
            sender=sender,
            sport=sport,
            contest_id=contest_id,
            candidate=candidate,
            now=now,
            logger=log,
        )
        persisted_announcements += outcome.persisted_announcements
        webhook_messages += outcome.webhook_messages
        send_failures += outcome.send_failures
        db_failures += outcome.db_failures
        cas_skips += outcome.cas_skips

    elapsed_ms = int((time.monotonic() - started_at) * 1000)
    log.info(
        "vip_bonus_complete sport=%s contest_id=%s candidates=%d "
        "persisted=%d webhook_messages=%d send_failures=%d db_failures=%d "
        "cas_skips=%d elapsed_ms=%d",
        sport,
        contest_id,
        len(candidates),
        persisted_announcements,
        webhook_messages,
        send_failures,
        db_failures,
        cas_skips,
        elapsed_ms,
    )

    return persisted_announcements
