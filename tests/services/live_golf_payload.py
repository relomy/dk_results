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
    cut: float = 1,
    win: float = 0.1,
    top5: float = 0.3,
    top10: float = 0.5,
    top20: float = 0.7,
) -> dict[str, Any]:
    """One ``main`` record with the capture's field names and types."""
    return {
        "course": "XX",
        "current_pos": current_pos,
        "current_score": current_score,
        "cut": cut,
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
        "top10": top10,
        "top10_dh": 0.45,
        "top10_start": 0.3,
        "top10_start_dh": 0.28,
        "top20": top20,
        "top20_dh": 0.66,
        "top20_start": 0.4,
        "top20_start_dh": 0.38,
        "top5": top5,
        "top5_dh": 0.27,
        "top5_start": 0.2,
        "top5_start_dh": 0.18,
        "win": win,
        "win_dh": 0.1,
        "win_start": 0.05,
        "win_start_dh": 0.05,
    }


def cut_record(score: float, prob: float, notables: str = "") -> dict[str, Any]:
    """One ``cuts`` entry."""
    return {"Score": score, "notables": notables, "prob": prob}


_DEFAULT_CUTS = (
    cut_record(-1.0, 0.35, "<a class='thru-notable'>F</a>"),
    cut_record(0.0, 0.4),
    cut_record(1.0, 0.25, "<a class='thru-notable'>14</a>"),
)


def live_golf_payload(*records: dict[str, Any], **sections: Any) -> dict[str, Any]:
    """The whole payload around ``records``; without any, the default field of the golf golden.

    ``sections`` replaces top-level keys. By default there is no cut, yet ``cuts`` has entries, as captured.
    """
    return {
        "ams": [],
        "course": "XX",
        "custom_avail": [],
        "cut_info": {"cut": "no", "cut_rounds": -1},
        "cuts": [dict(entry) for entry in _DEFAULT_CUTS],
        "hole_totals": {},
        "main": list(records) or _default_field(),
        "other_events": [],
        "others": {"event_name": [{"event_name": "Synthetic Invitational"}], "iso": "2026-10-04T11:56:30+00:00"},
        "placehold": "",
        "player_scores": {},
        "tournament_status": "",
        "weather": {},
        "winning_score": {},
        **sections,
    }


def _chances(win: float, top5: float, top10: float, top20: float) -> dict[str, Any]:
    return {"win": win, "top5": top5, "top10": top10, "top20": top20}


def _default_field() -> list[dict[str, Any]]:
    return [
        golfer_record(
            "Scheffler, Scottie",
            10001,
            current_pos="1",
            current_score=-11,
            today=-5.0,
            thru="F",
            # The capture has a probability a hair over 1.
            **_chances(0.612345, 0.93, 0.987, 1.00000000000003),
        ),
        golfer_record(
            "McIlroy, Rory",
            10002,
            current_pos="3",
            current_score=-8,
            today=-2.0,
            thru="14",
            **_chances(0.1525, 0.61, 0.82, 0.955),
        ),
        golfer_record(
            "Rahm, Jon",
            10003,
            current_pos="T5",
            current_score=-6,
            today=0.0,
            thru="0",
            teetime="1:45",
            **_chances(0.081, 0.424, 0.67, 0.888),
        ),
        golfer_record(
            "Schauffele, Xander",
            10004,
            current_pos="T63",
            current_score=3,
            today=1.0,
            thru="9",
            **_chances(0.0, 0.0004, 0.0031, 0.0212),
        ),
        golfer_record(
            "Hovland, Viktor",
            10005,
            current_pos="WD",
            current_score=2,
            today=_NAN,
            thru="-",
            teetime="-",
            **_chances(_NAN, _NAN, _NAN, _NAN),
        ),
        golfer_record(
            "Morikawa, Collin",
            10006,
            current_pos="T12",
            current_score=-4,
            today=-1.0,
            thru="F",
            **_chances(0.032, 0.215, 0.441, 0.73),
        ),
        golfer_record(
            "Fleetwood, Tommy",
            10007,
            current_pos="T12",
            current_score=-4,
            today=2.0,
            thru="7",
            **_chances(0.027, 0.198, 0.4125, 0.702),
        ),
        # A field golfer no DraftKings pool row names; "Sahith Theegala" is in the pool and not here.
        golfer_record("Noh, S.Y.", 10008, current_pos="T20", current_score=-2, today=-2.0, thru="F"),
        # DraftKings names these two "Sam Stevens" (a Name correction) and "Matthew Fitzpatrick" (fuzzy).
        golfer_record("Stevens, Samuel", 10009, current_pos="T25", current_score=-1, today=1.0, thru="F"),
        golfer_record("Fitzpatrick, Matt", 10010, current_pos="T30", current_score=0, today=0.0, thru="11"),
    ]


def assumed_cut_in_play_field() -> LiveField:
    """The golf golden's field while a cut is in play.

    Assumed: the only capture had no cut, so the ``cut_info`` of a cut in play, and what DataGolf sends
    then for a golfer's ``cut``, are unverified.
    """
    make_cut = {10001: 1, 10002: 0.99875, 10003: 0.9712, 10004: 0.1834, 10005: _NAN, 10006: 0.952, 10007: 0.9405}
    records = [{**record, "cut": make_cut.get(record["dg_id"], record["cut"])} for record in _default_field()]
    return live_golf_field(
        *records,
        cut_info={"cut": "65 and ties", "cut_rounds": 2},
        cuts=[cut_record(0.0, 0.1215), cut_record(1.0, 0.5482), cut_record(2.0, 0.2801), cut_record(3.0, 0.0502)],
    )


def live_golf_body(payload: dict[str, Any] | None = None) -> str:
    """The response body: plain JSON with bare ``NaN``."""
    return json.dumps(payload if payload is not None else live_golf_payload())


def live_golf_field(*records: dict[str, Any], **sections: Any) -> LiveField:
    """``live_golf_payload(*records, **sections)`` parsed the way the library parses a response."""
    return parse_live_field(json.loads(live_golf_body(live_golf_payload(*records, **sections))))
