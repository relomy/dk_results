"""Live golf: DataGolf's in-tournament state joined onto golf pool rows.

read_datagolf owns fetching, parsing, name normalization and the Golfer match. This module owns what
the snapshot contract emits for a match.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from functools import partial
from typing import Any

import requests
from read_datagolf.live import LiveField, LiveGolfer, fetch_live_field, match_golfers
from urllib3.exceptions import ReadTimeoutError

from dk_results.services.snapshot_v3.normalize import to_utc_iso

FETCH_TIMEOUT_SECONDS = 5

logger = logging.getLogger(__name__)


class LiveGolfSource:
    """One snapshot build's DataGolf live field, joined onto golf pool rows.

    ``fetch`` is called on first use and at most once. A failure is logged with its reason and leaves
    every golf payload of the build without Live golf; it never fails the build.
    """

    def __init__(self, fetch: Callable[[], LiveField]) -> None:
        self._fetch = fetch
        self._fetched = False
        self._field: LiveField | None = None

    def _live_field(self) -> LiveField | None:
        if not self._fetched:
            self._fetched = True
            try:
                self._field = self._fetch()
            except Exception as exc:
                logger.warning(
                    "live golf omitted: %s (%s: %s)", _failure_reason(exc), type(exc).__name__, exc, exc_info=True
                )
        return self._field

    def add_to(self, players: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The pool rows, each exactly matched golfer's with its ``live_golf``."""
        field = self._live_field()
        if field is None:
            return players
        matches = match_golfers([row["name"] for row in players], field, corrections=())
        as_of = to_utc_iso(field.as_of)
        cut_in_play = _cut_in_play(field)
        rows: list[dict[str, Any]] = []
        for row in players:
            match = matches[row["name"]]
            if match is None or match.matched_by != "exact":
                logger.info("live golf omitted for golfer=%s: no DataGolf match", row["name"].strip())
                rows.append(row)
                continue
            golfer = match.golfer
            state = {"as_of": as_of, "matched_by": "exact", **_leaderboard(golfer), **_chances(golfer, cut_in_play)}
            rows.append({**row, "live_golf": state})
        return rows

    def live_cut(self, rows: list[dict[str, Any]]) -> dict[str, Any] | None:
        """The tournament's ``live_cut`` to publish beside ``rows``; None leaves it out.

        ``rows`` are what ``add_to`` returned. When none carries ``live_golf`` the feed was dropped for
        this pool, so the Cut distribution goes with it.
        """
        if not any("live_golf" in row for row in rows):
            return None
        field = self._live_field()
        if field is None or not _cut_in_play(field):
            return None
        distribution = _distribution(field)
        return {"distribution": distribution, "as_of": to_utc_iso(field.as_of)} if distribution else None


def production_live_golf() -> LiveGolfSource:
    """A build's source over the real DataGolf, with a short time limit and no retries."""
    return LiveGolfSource(partial(fetch_live_field, timeout=FETCH_TIMEOUT_SECONDS, retries=0))


def _failure_reason(exc: Exception) -> str:
    # requests raises a ConnectionError, not a Timeout, when the limit is hit while reading the body.
    if isinstance(exc, requests.Timeout) or any(isinstance(arg, ReadTimeoutError) for arg in exc.args):
        return "time limit"
    if isinstance(exc, requests.RequestException):
        return "HTTP failure"
    return "parse failure"


def _leaderboard(golfer: LiveGolfer) -> dict[str, Any]:
    """The golfer's contract fields, leaving out what DataGolf sent nothing usable for.

    A withdrawn golfer keeps only the position. ``thru`` "0" or "-" means no hole is played yet; a
    golfer at "0" has not started, so carries the tee time instead.
    """
    withdrawn = golfer.position == "WD"
    started = golfer.thru not in (None, "0", "-")
    fields = {
        "dg_id": golfer.dg_id,
        "position": golfer.position,
        "score_to_par": None if withdrawn else _finite(golfer.score_to_par),
        "today": None if withdrawn else _finite(golfer.today),
        "thru": golfer.thru if started and not withdrawn else None,
        "tee_time": golfer.tee_time if golfer.thru == "0" and golfer.tee_time != "-" and not withdrawn else None,
    }
    return {key: value for key, value in fields.items() if value is not None}


def _cut_in_play(field: LiveField) -> bool:
    """A cut is in play unless DataGolf says "no"; with no ``cut_info`` there is no cut.

    ``cuts`` is not the gate: it has entries in a no-cut event too. Unverified after the cut is made.
    """
    return bool(field.cut_info) and field.cut_info.get("cut") != "no"


def _distribution(field: LiveField) -> list[dict[str, float]]:
    """The usable ``cuts`` entries, those with a finite score and probability, by score ascending."""
    pairs = ((_finite(cut.score), _finite(cut.probability)) for cut in field.cuts)
    usable = sorted(
        (score, probability) for score, probability in pairs if score is not None and probability is not None
    )
    return [{"score_to_par": score, "pct": _pct(probability)} for score, probability in usable]


def _chances(golfer: LiveGolfer, cut_in_play: bool) -> dict[str, float]:
    fractions = {
        "make_cut_pct": golfer.make_cut if cut_in_play else None,
        "win_pct": golfer.win,
        "top5_pct": golfer.top5,
        "top10_pct": golfer.top10,
        "top20_pct": golfer.top20,
    }
    finite = ((key, _finite(value)) for key, value in fractions.items())
    return {key: _pct(value) for key, value in finite if value is not None}


def _pct(fraction: float) -> float:
    """DataGolf's fraction as percentage points within [0, 100]."""
    return round(min(100.0, max(0.0, fraction * 100)), 2)


def _finite(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None
