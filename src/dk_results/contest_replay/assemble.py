"""Turn a contest's Timeline into the replay document, thinned to at most ``MAX_STEPS`` steps."""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Sequence
from typing import Any

from dk_results.contest_replay.models import MAX_STEPS, Replay
from dk_results.contest_replay.timeline import Slot, Step, Timeline
from dk_results.contest_replay.turning import Swing, explaining_player, margins, turning_points


def _evenly(items: Sequence[int], count: int) -> list[int]:
    if count >= len(items):
        return list(items)
    return [items[(2 * i + 1) * len(items) // (2 * count)] for i in range(max(count, 0))]


def _capped(steps: int, swings: dict[str, list[Swing]]) -> dict[str, list[Swing]]:
    """``swings`` with the smallest changes dropped until their steps, with the first and last, fit.

    Crossings are kept ahead of every other change.
    """
    largest = sorted(
        (s for points in swings.values() for s in points),
        key=lambda s: (s.kind in {"gain", "loss"}, -abs(s.delta), s.step),
    )
    allowed = {0, steps - 1}
    for swing in largest:
        if len(allowed) < MAX_STEPS:
            allowed.add(swing.step)
    if steps <= MAX_STEPS:
        return swings
    return {key: [s for s in points if s.step in allowed] for key, points in swings.items()}


def kept_steps(steps: Sequence[Step], turning: set[int]) -> list[int]:
    """The step indices to publish: all, or first, last, turning points, both sides of each gap, then an even fill.

    When the gaps alone would not fit, an even selection of their sides is kept.
    """
    count = len(steps)
    if count <= MAX_STEPS:
        return list(range(count))
    required = {0, count - 1} | turning
    gap_sides = sorted({i for step in range(count) if steps[step].gap_before for i in (step - 1, step)} - required)
    required.update(_evenly(gap_sides, MAX_STEPS - len(required)))
    rest = [i for i in range(count) if i not in required]
    required.update(_evenly(rest, MAX_STEPS - len(required)))
    return sorted(required)


def _signature(slots: Sequence[Slot]) -> list[str]:
    return sorted(repr(slot) for slot in slots)


def _lineups(steps: Sequence[Step], entry_key: str) -> list[tuple[int, tuple[Slot, ...]]]:
    """(step, slots) each time the VIP's lineup changes, whatever order the slots come in."""
    changes: list[tuple[int, tuple[Slot, ...]]] = []
    previous: list[str] | None = None
    for index, step in enumerate(steps):
        vip = step.vips.get(entry_key)
        if vip is None or vip.slots is None:
            continue
        if _signature(vip.slots) != previous:
            changes.append((index, vip.slots))
            previous = _signature(vip.slots)
    return changes


def _slots_at(lineups: list[tuple[int, tuple[Slot, ...]]], step: int) -> tuple[Slot, ...]:
    return next((slots for start, slots in reversed(lineups) if start <= step), ())


def _turning_point(timeline: Timeline, swing: Swing, slots: Sequence[Slot], step: int) -> dict[str, Any]:
    ownership = {key: info.ownership_pct for key, info in timeline.players.items()}
    found = explaining_player(timeline.steps, swing, slots, ownership)
    player = None
    if found is not None:
        key, gained, rostered = found
        info = timeline.players[key]
        player = {
            "player_key": key,
            "name": info.name,
            "gained": gained,
            "rostered": rostered,
            "ownership_pct": info.ownership_pct,
        }
    return {"step": step, "kind": swing.kind, "margin": swing.margin, "player": player}


def _published_lineups(lineups: list[tuple[int, tuple[Slot, ...]]], kept: list[int]) -> list[dict[str, Any]]:
    """``lineups`` on the published step numbers; of two changes landing on one step the later wins."""
    landed: dict[int, tuple[Slot, ...]] = {}
    for start, slots in lineups:
        landed[bisect_left(kept, start)] = slots
    published: dict[int, tuple[Slot, ...]] = {}
    previous: list[str] | None = None
    for position, slots in landed.items():
        if _signature(slots) != previous:
            published[position] = slots
            previous = _signature(slots)
    return [
        {
            "from_step": position,
            "slots": [{"slot": s.slot, "player_key": s.player_key, "multiplier": s.multiplier} for s in slots],
        }
        for position, slots in published.items()
        if position < len(kept)
    ]


def _vip(timeline: Timeline, entry_key: str, swings: list[Swing], kept: list[int]) -> dict[str, Any]:
    lineups = _lineups(timeline.steps, entry_key)
    states = [timeline.steps[i].vips.get(entry_key) for i in kept]
    return {
        "entry_key": entry_key,
        "name": timeline.vip_names[entry_key],
        "points": [state.points if state else None for state in states],
        "rank": [state.rank if state else None for state in states],
        "lineups": _published_lineups(lineups, kept),
        "turning_points": [
            _turning_point(timeline, swing, _slots_at(lineups, swing.step), kept.index(swing.step)) for swing in swings
        ],
    }


def _player(timeline: Timeline, key: str, kept: list[int]) -> dict[str, Any]:
    info = timeline.players[key]
    states = [timeline.steps[i].players.get(key) for i in kept]
    return {
        "name": info.name,
        "position": info.position,
        "team": info.team,
        "ownership_pct": info.ownership_pct,
        "game_start": info.game_start,
        "points": [state.points if state else None for state in states],
        "status": [state.status if state else None for state in states],
    }


def _final_order(timeline: Timeline, entry_key: str) -> tuple[bool, int, str]:
    rank = next(
        (vip.rank for step in reversed(timeline.steps) if (vip := step.vips.get(entry_key)) and vip.rank is not None),
        None,
    )
    return rank is None, rank or 0, entry_key


def _rostered(steps: Sequence[Step]) -> list[str]:
    """Every player key any VIP rostered at any step."""
    lineups = (vip.slots or () for step in steps for vip in step.vips.values())
    return sorted({slot.player_key for slots in lineups for slot in slots if slot.player_key})


def _published_steps(steps: Sequence[Step], kept: list[int]) -> list[dict[str, Any]]:
    """The kept steps; a gap before a dropped step is carried to the next kept one."""
    return [
        {
            "at": steps[index].at,
            "cash_points": steps[index].cash_points,
            "gap_before": any(step.gap_before for step in steps[previous + 1 : index + 1]),
        }
        for previous, index in zip([-1, *kept], kept, strict=False)
    ]


def build_replay(timeline: Timeline, *, completed_at: str | None, entry_count: int | None) -> dict[str, Any]:
    """The validated replay document of ``timeline``, which must have at least one step."""
    entry_keys = sorted(timeline.vip_keys(), key=lambda key: _final_order(timeline, key))
    swings = _capped(
        len(timeline.steps),
        {key: turning_points(margins(timeline.steps, key), timeline.sport, timeline.ends_final) for key in entry_keys},
    )
    kept = kept_steps(timeline.steps, {swing.step for points in swings.values() for swing in points})
    document = {
        "schema_version": 1,
        "contest_id": timeline.contest_id,
        "sport": timeline.sport,
        "contest_name": timeline.name,
        "start_time": timeline.start_time,
        "completed_at": timeline.completed_at or completed_at,
        "ends_final": timeline.ends_final,
        "paid_places": timeline.paid_places,
        "entry_count": entry_count,
        "steps": _published_steps(timeline.steps, kept),
        "players": {key: _player(timeline, key, kept) for key in _rostered(timeline.steps)},
        "vips": [_vip(timeline, key, swings[key], kept) for key in entry_keys],
    }
    Replay.model_validate(document)
    return document
