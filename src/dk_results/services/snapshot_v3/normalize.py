"""Shared normalization helpers for snapshot v3."""

from __future__ import annotations

import datetime
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any
from zoneinfo import ZoneInfo

from dk_results.domain.draftables import Game
from dk_results.domain.game_status import is_locked_slot

LOCKED_PLAYER_NAME = "LOCKED 🔒"


def is_locked_snapshot_slot(slot: Any) -> bool:
    """Recognize explicit domain locks and the exact legacy snapshot sentinel."""
    if is_locked_slot(slot):
        return True
    if not isinstance(slot, Mapping):
        return False
    name = str(slot.get("player_name") or slot.get("name") or "")
    return name == LOCKED_PLAYER_NAME


def to_utc_iso(value: datetime.datetime | str | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        text = text.replace("Z", "+00:00")
        try:
            value = datetime.datetime.fromisoformat(text)
        except ValueError:
            return None

    if value.tzinfo is None:
        value = value.replace(tzinfo=ZoneInfo("America/New_York"))
    value = value.astimezone(datetime.UTC)
    return value.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def completed_at_field(completed_at: object) -> dict[str, str]:
    """The ``completed_at`` contest key, omitted (never null) when there is no stamp."""
    return {"completed_at": str(completed_at)} if completed_at else {}


def live_cut_field(live_cut: object) -> dict[str, object]:
    """The ``live_cut`` sport payload key, omitted (never null) when there is no Cut distribution."""
    return {} if live_cut is None else {"live_cut": live_cut}


def games_field(games: Sequence[Game]) -> dict[str, object]:
    """The ``games`` sport payload key, omitted (never null or empty) when no game is known."""
    rows = [
        {
            "competition_id": game.competition_id,
            "away": game.away,
            "home": game.home,
            "state": game.state,
            "start_time": game.start_time.isoformat().replace("+00:00", "Z"),
            **({} if game.time_remaining_minutes is None else {"time_remaining_minutes": game.time_remaining_minutes}),
        }
        for game in games
    ]
    return {"games": rows} if rows else {}


def to_float(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        text = value.strip().replace("$", "").replace(",", "")
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None
    return None


def to_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value.is_integer():
            return int(value)
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            return None
    return None


def money_to_cents(value: Any) -> int | None:
    """Dollars (a number, or text such as ``"$1,000"``) as whole cents; None when unparseable."""
    try:
        number = None if isinstance(value, bool) else to_float(value)
    except OverflowError:
        return None
    return None if number is None or not math.isfinite(number) else round(number * 100)


def to_positions_paid(value: Any) -> int | None:
    """The paid-position count when the source carries a usable one, else None."""
    if isinstance(value, str) and value.strip().isdecimal():
        value = int(value)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None


def normalize_name(value: Any) -> str:
    return str(value or "").strip().lower()


def slug(value: Any) -> str:
    normalized = normalize_name(value)
    if not normalized:
        return ""
    return re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")


_LINEUP_SLOT_KEYS = ("players_live", "slots", "lineup", "players")


def resolve_lineup_slots(row: dict[str, Any]) -> list[Any] | None:
    """First list-shaped slot collection on a vip-lineup-like row, by priority.

    Checks the normalized ``players_live`` key snapshot v3 writes, then the
    raw ``slots``/``lineup``/``players`` shapes seen on ingest.
    """
    for key in _LINEUP_SLOT_KEYS:
        slots = row.get(key)
        if isinstance(slots, list):
            return slots
    return None


_LIVE_STATUS_MARKERS = ("in progress", "live", "q1", "q2", "q3", "q4", "ot", "thru", "hole")
_FINAL_STATUS_MARKERS = ("final", "complete", "completed", "postponed", "canceled", "cancelled")


def is_live_time_status(time_status: str) -> bool:
    """Whether a Scorecard's ``timeRemaining``, minutes left or status text, says the player is live."""
    minutes = to_float(time_status)
    if minutes is not None:
        return minutes > 0
    text = time_status.strip().lower()
    if any(marker in text for marker in _FINAL_STATUS_MARKERS):
        return False
    return ":" in text or any(marker in text for marker in _LIVE_STATUS_MARKERS)


def contest_key(sport: str, contest_id: object) -> str:
    """The snapshot's key for a contest, from its lowercase sport name."""
    return f"{sport}:{contest_id}"
