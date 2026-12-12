"""A synthetic DataGolf ``get-main-data/pga`` payload in the real capture's shape; every value is invented.

Golfer names are real, because the name cases need them. ``live_golf_body`` serves it as DataGolf does:
plain JSON with bare ``NaN`` values.
"""

from __future__ import annotations

import json
from typing import Any

from read_datagolf.live import LiveField, parse_live_field

_NAN = float("nan")


def golfer_record(
    name: str,
    dg_id: int,
    *,
    current_pos: str = "T5",
    current_score: float = -6,
    today: float = -3.0,
    thru: str = "F",
    teetime: str = "9:55",
) -> dict[str, Any]:
    """One ``main`` record with the capture's field names and types."""
    return {
        "course": "XX",
        "current_pos": current_pos,
        "current_score": current_score,
        "cut": 1,
        "cut_dh": 1,
        "cut_start": 0.5,
        "cut_start_dh": 0.5,
        "dg_id": dg_id,
        "end_hole": 18,
        "flag": "USA",
        "name": name,
        "player_num": dg_id + 10000,
        "round": 2,
        "teetime": teetime,
        "thru": thru,
        "thru_sort": 18.0,
        "time": "11-12-2026 16:34",
        "today": today,
        "top10": 0.5,
        "top10_dh": 0.45,
        "top10_start": 0.3,
        "top10_start_dh": 0.28,
        "top20": 0.7,
        "top20_dh": 0.66,
        "top20_start": 0.4,
        "top20_start_dh": 0.38,
        "top5": 0.3,
        "top5_dh": 0.27,
        "top5_start": 0.2,
        "top5_start_dh": 0.18,
        "win": 0.1,
        "win_dh": 0.1,
        "win_start": 0.05,
        "win_start_dh": 0.05,
    }


def live_golf_payload(*records: dict[str, Any]) -> dict[str, Any]:
    """The whole payload around ``records``; without any, the default field of the golf golden."""
    return {
        "ams": [],
        "course": "XX",
        "custom_avail": [],
        "cut_info": {"cut": "no", "cut_rounds": -1},
        "cuts": [
            {"Score": -1.0, "notables": "<a class='thru-notable'>F</a>", "prob": 0.35},
            {"Score": 0.0, "notables": "", "prob": 0.4},
            {"Score": 1.0, "notables": "<a class='thru-notable'>14</a>", "prob": 0.25},
        ],
        "hole_totals": {},
        "main": list(records) or _default_field(),
        "other_events": [],
        "others": {"event_name": [{"event_name": "Synthetic Invitational"}], "iso": "2026-10-04T11:56:30+00:00"},
        "placehold": "",
        "player_scores": {},
        "tournament_status": "",
        "weather": {},
        "winning_score": {},
    }


def _default_field() -> list[dict[str, Any]]:
    return [
        golfer_record("Scheffler, Scottie", 10001, current_pos="1", current_score=-11, today=-5.0, thru="F"),
        golfer_record("McIlroy, Rory", 10002, current_pos="3", current_score=-8, today=-2.0, thru="14"),
        golfer_record("Rahm, Jon", 10003, current_pos="T5", current_score=-6, today=0.0, thru="0", teetime="1:45"),
        golfer_record("Schauffele, Xander", 10004, current_pos="T63", current_score=3, today=1.0, thru="9"),
        golfer_record("Hovland, Viktor", 10005, current_pos="WD", current_score=2, today=_NAN, thru="-", teetime="-"),
        golfer_record("Morikawa, Collin", 10006, current_pos="T12", current_score=-4, today=-1.0, thru="F"),
        golfer_record("Fleetwood, Tommy", 10007, current_pos="T12", current_score=-4, today=2.0, thru="7"),
        # A field golfer no DraftKings pool row names; "Sahith Theegala" is in the pool and not here.
        golfer_record("Noh, S.Y.", 10008, current_pos="T20", current_score=-2, today=-2.0, thru="F"),
        # DraftKings names these two "Sam Stevens" (a Name correction) and "Matthew Fitzpatrick" (fuzzy).
        golfer_record("Stevens, Samuel", 10009, current_pos="T25", current_score=-1, today=1.0, thru="F"),
        golfer_record("Fitzpatrick, Matt", 10010, current_pos="T30", current_score=0, today=0.0, thru="11"),
    ]


def live_golf_body(payload: dict[str, Any] | None = None) -> str:
    """The response body: plain JSON with bare ``NaN``."""
    return json.dumps(payload if payload is not None else live_golf_payload())


def live_golf_field(*records: dict[str, Any]) -> LiveField:
    """``live_golf_payload(*records)`` parsed the way the library parses a response."""
    return parse_live_field(json.loads(live_golf_body(live_golf_payload(*records))))
