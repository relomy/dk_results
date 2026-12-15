"""Presence rules: expectations that a field is filled in a given state.

Unlike the checks in ``validate`` they never block publishing: a broken rule is recorded as a
presence warning, a ``{"path", "rule"}`` object.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any, TypedDict

from dk_results.analytics.game_status import classify_game_status
from dk_results.domain.slot_listings import CAPTAIN_SLOT


class PresenceRule(StrEnum):
    """The rule ids a presence warning names. The contract keeps ``rule`` an open string, so a new rule is additive."""

    CASHING_ROW_HAS_PAYOUT = "cashing_row_has_payout"
    UNLOCKED_VIP_SLOT_HAS_PLAYER_KEY = "unlocked_vip_slot_has_player_key"
    IN_PROGRESS_PLAYER_HAS_STATS = "in_progress_player_has_stats"


class PresenceWarningRow(TypedDict):
    path: str
    rule: PresenceRule


_IN_PROGRESS_PLAYER_FIELDS = ("stats_text", "rt_projection")


def _presence_warning(path: str, rule: PresenceRule) -> PresenceWarningRow:
    return {"path": path, "rule": rule}


def _indexed_dict_rows(rows: Any) -> list[tuple[int, dict[str, Any]]]:
    return [(index, row) for index, row in enumerate(rows) if isinstance(row, dict)] if isinstance(rows, list) else []


def _cashing_row_warnings(contest_path: str, contest: dict[str, Any]) -> list[PresenceWarningRow]:
    return [
        _presence_warning(f"{contest_path}.standings[{index}].payout_cents", PresenceRule.CASHING_ROW_HAS_PAYOUT)
        for index, row in _indexed_dict_rows(contest.get("standings"))
        if row.get("is_cashing") is True and row.get("payout_cents") is None
    ]


def _unlocked_slot_warnings(contest_path: str, contest: dict[str, Any]) -> list[PresenceWarningRow]:
    warnings: list[PresenceWarningRow] = []
    for vip_index, vip in _indexed_dict_rows(contest.get("vip_lineups")):
        for slot_index, slot in _indexed_dict_rows(vip.get("players_live")):
            if slot.get("is_locked") is not True and slot.get("player_key") is None:
                path = f"{contest_path}.vip_lineups[{vip_index}].players_live[{slot_index}].player_key"
                warnings.append(_presence_warning(path, PresenceRule.UNLOCKED_VIP_SLOT_HAS_PLAYER_KEY))
    return warnings


def _held_player_slots(sport_payload: dict[str, Any]) -> dict[str, set[str]]:
    """Player key to the roster slots the sport's tracked VIPs hold it in, locked slots left out."""
    held: dict[str, set[str]] = {}
    for _, contest in _indexed_dict_rows(sport_payload.get("contests")):
        for _, vip in _indexed_dict_rows(contest.get("vip_lineups")):
            for _, slot in _indexed_dict_rows(vip.get("players_live")):
                if slot.get("is_locked") is not True and slot.get("player_key") is not None:
                    held.setdefault(str(slot["player_key"]), set()).add(str(slot.get("slot")))
    return held


def _expected_player_fields(slots: set[str]) -> tuple[str, ...]:
    """A Captain-only holder gives the row no ``rt_projection``: it is not copied from a Captain Scorecard."""
    return ("stats_text",) if slots == {CAPTAIN_SLOT} else _IN_PROGRESS_PLAYER_FIELDS


def _held_in_play_fields(player: dict[str, Any], held: dict[str, set[str]]) -> tuple[str, ...]:
    """The fields a row is expected to fill: none unless it is in play, a tracked VIP holds it and it has scored."""
    slots = held.get(str(player.get("player_key")))
    if slots is None or classify_game_status(player.get("game_status")).in_play is not True:
        return ()
    if player.get("fantasy_points") in (None, 0):
        return ()
    return _expected_player_fields(slots)


def _in_progress_player_warnings(sport: str, sport_payload: dict[str, Any]) -> list[PresenceWarningRow]:
    held = _held_player_slots(sport_payload)
    return [
        _presence_warning(f"sports.{sport}.players[{index}].{field}", PresenceRule.IN_PROGRESS_PLAYER_HAS_STATS)
        for index, player in _indexed_dict_rows(sport_payload.get("players"))
        for field in _held_in_play_fields(player, held)
        if player.get(field) is None
    ]


def _sport_presence_warnings(sport: str, sport_payload: dict[str, Any]) -> list[PresenceWarningRow]:
    warnings = _in_progress_player_warnings(sport, sport_payload)
    for index, contest in _indexed_dict_rows(sport_payload.get("contests")):
        contest_path = f"sports.{sport}.contests[{index}]"
        warnings.extend(_cashing_row_warnings(contest_path, contest))
        warnings.extend(_unlocked_slot_warnings(contest_path, contest))
    return warnings


def collect_presence_warnings(payload: dict[str, Any]) -> list[PresenceWarningRow]:
    """Presence rules a snapshot breaks, one ``{"path", "rule"}`` per blank field; never blocks publishing."""
    sports = payload.get("sports")
    if not isinstance(sports, dict):
        return []
    return [
        warning
        for sport, sport_payload in sports.items()
        if isinstance(sport_payload, dict)
        for warning in _sport_presence_warnings(str(sport), sport_payload)
    ]
