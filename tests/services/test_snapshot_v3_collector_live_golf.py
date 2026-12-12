"""Live golf through ``collect_snapshot``: a fake field on ``SnapshotSources``, exact rows and log lines."""

from collections.abc import Callable
from dataclasses import replace
from functools import partial

import pytest
import requests
from read_datagolf.live import LIVE_URL, LiveField, fetch_live_field
from urllib3 import HTTPConnectionPool
from urllib3.exceptions import ReadTimeoutError

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3 import pipeline
from dk_results.services.snapshot_v3.collector import collect_snapshot, production_sources
from dk_results.services.snapshot_v3.live_golf import LiveGolfSource
from tests.services.live_golf_payload import golfer_record, live_golf_body, live_golf_field, live_golf_payload

_AS_OF = "2026-10-04T11:56:30Z"
_LOGGER = "dk_results.services.snapshot_v3.live_golf"
_ROW = ContestRow(
    dk_id=321,
    name="PGA $20 Double Up",
    draft_group=8,
    positions_paid=1,
    start_date="2026-10-04T08:00:00",
    entry_fee=25,
    entries=2,
)


@pytest.fixture
def collect_golf(make_dk, make_contest_db, make_sources, salary_row) -> Callable[..., dict]:
    """``collect_golf(names, live_golf=...)``: the collected bundle of a golf pool of ``names``."""

    def collect(names: list[str], *, live_golf: LiveGolfSource | None, sport: str = "GOLF") -> dict:
        dk = make_dk(
            salary_rows=[
                salary_row(name, "", "Synthetic Invitational", str(100 + index), pos="G")
                for index, name in enumerate(names)
            ]
        )
        sources = replace(make_sources(dk, make_contest_db(by_id=_ROW)), live_golf=live_golf)
        return collect_snapshot(sport=sport, contest_id=321, sources=sources).bundle

    return collect


def _serving(field: LiveField) -> LiveGolfSource:
    return LiveGolfSource(lambda: field)


def _live_golf_by_name(bundle: dict) -> dict:
    return {row["name"]: row.get("live_golf") for row in bundle["players"]}


def _live_golf_log(caplog) -> list[str]:
    return [record.getMessage() for record in caplog.records if record.name == _LOGGER]


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        pytest.param(
            {"current_pos": "WD", "current_score": 2, "today": float("nan"), "thru": "-", "teetime": "-"},
            {"position": "WD"},
            id="withdrawn",
        ),
        pytest.param(
            {"current_pos": "WD", "current_score": 2, "today": 1.0, "thru": "0", "teetime": "9:55"},
            {"position": "WD"},
            id="withdrawn_before_starting",
        ),
        pytest.param(
            {"current_pos": "T5", "current_score": -6, "today": 0.0, "thru": "0", "teetime": "1:45"},
            {"position": "T5", "score_to_par": -6, "today": 0.0, "tee_time": "1:45"},
            id="not_started",
        ),
        pytest.param(
            {"current_pos": "T5", "current_score": -6, "today": 0.0, "thru": "0", "teetime": "-"},
            {"position": "T5", "score_to_par": -6, "today": 0.0},
            id="not_started_without_a_tee_time",
        ),
        pytest.param(
            {"current_pos": "T5", "current_score": -6, "today": float("nan"), "thru": "-"},
            {"position": "T5", "score_to_par": -6},
            id="thru_dash",
        ),
        pytest.param(
            {"current_pos": "", "current_score": float("inf"), "today": float("-inf"), "thru": "", "teetime": ""},
            {},
            id="empty_and_not_finite",
        ),
    ],
)
def test_a_leaderboard_field_datagolf_has_nothing_usable_for_is_omitted(collect_golf, record, expected) -> None:
    field = live_golf_field(golfer_record("Hovland, Viktor", 10005, **record))

    bundle = collect_golf(["Viktor Hovland"], live_golf=_serving(field))

    assert _live_golf_by_name(bundle) == {
        "Viktor Hovland": {"as_of": _AS_OF, "matched_by": "exact", "dg_id": 10005, **expected}
    }


def test_a_match_needs_no_dg_id(collect_golf) -> None:
    record = golfer_record("Hovland, Viktor", 10005, current_pos="1", current_score=-9, today=-4.0, thru="F")
    del record["dg_id"]

    bundle = collect_golf(["Viktor Hovland"], live_golf=_serving(live_golf_field(record)))

    assert _live_golf_by_name(bundle)["Viktor Hovland"] == {
        "as_of": _AS_OF,
        "matched_by": "exact",
        "position": "1",
        "score_to_par": -9,
        "today": -4.0,
        "thru": "F",
    }


@pytest.mark.parametrize(
    ("dk_name", "dg_name"),
    [
        ("Blaine Hale Jr.", "Hale Jr, Blaine"),
        ("Jay Card", "Card III, Jay"),
        ("S.Y. Noh", "Noh, S.Y."),
        ("Nicolai Hojgaard", "Højgaard, Nicolai"),
    ],
)
def test_names_are_compared_under_read_datagolfs_normalization(collect_golf, dk_name, dg_name) -> None:
    bundle = collect_golf([dk_name], live_golf=_serving(live_golf_field(golfer_record(dg_name, 10001))))

    assert _live_golf_by_name(bundle)[dk_name]["matched_by"] == "exact"


@pytest.mark.parametrize(
    ("records", "dk_name"),
    [
        pytest.param(
            [golfer_record("Kim, Tom", 10001), golfer_record("Kim, Tom", 10002)], "Tom Kim", id="name_shared_by_two"
        ),
        pytest.param([golfer_record("Fitzpatrick, Matt", 10001)], "Matthew Fitzpatrick", id="only_similar"),
        pytest.param([golfer_record("Rahm, Jon", 10001)], "Sahith Theegala", id="not_in_the_field"),
    ],
)
def test_an_unmatched_golfer_has_no_live_golf_and_is_logged_by_draftkings_name(
    collect_golf, caplog, records, dk_name
) -> None:
    caplog.set_level("INFO", logger=_LOGGER)

    bundle = collect_golf([dk_name], live_golf=_serving(live_golf_field(*records)))

    assert _live_golf_by_name(bundle) == {dk_name: None}
    assert _live_golf_log(caplog) == [f"live golf omitted for golfer={dk_name}: no DataGolf match"]


class _DataGolfSession:
    """The DataGolf HTTP edge: answers every GET with ``answer``, raising it when it is an exception."""

    def __init__(self, answer: str | int | Exception) -> None:
        self._answer = answer
        self.timeouts: list[float] = []

    def get(self, url: str, *, params=None, timeout: float) -> requests.Response:
        self.timeouts.append(timeout)
        if isinstance(self._answer, Exception):
            raise self._answer
        response = requests.Response()
        response.url = url
        response.status_code = self._answer if isinstance(self._answer, int) else 200
        response._content = str(self._answer).encode()
        return response


def _fetching(session: _DataGolfSession) -> LiveGolfSource:
    return LiveGolfSource(partial(fetch_live_field, timeout=5, retries=0, session=session))


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        pytest.param(requests.ReadTimeout("read timed out"), "time limit (ReadTimeout: read timed out)", id="timeout"),
        pytest.param(
            # requests reports a time limit hit while reading the body as a ConnectionError.
            requests.ConnectionError(ReadTimeoutError(HTTPConnectionPool("datagolf"), LIVE_URL, "Read timed out.")),
            "time limit (ConnectionError: HTTPConnectionPool(host='datagolf', port=None): Read timed out.)",
            id="timeout_reading_the_body",
        ),
        pytest.param(
            requests.ConnectionError("no route"), "HTTP failure (ConnectionError: no route)", id="unreachable"
        ),
        pytest.param(503, f"HTTP failure (HTTPError: 503 Server Error: None for url: {LIVE_URL})", id="status"),
        pytest.param(
            '{"main": []}',
            "parse failure (ValueError: malformed live payload: KeyError('others'))",
            id="unexpected_shape",
        ),
    ],
)
def test_a_failed_fetch_omits_live_golf_and_is_logged_once_for_the_build(collect_golf, caplog, answer, reason) -> None:
    session = _DataGolfSession(answer)
    live_golf = _fetching(session)

    bundles = [
        collect_golf(["Jon Rahm"], live_golf=live_golf, sport="GOLF"),
        collect_golf(["Jon Rahm"], live_golf=live_golf, sport="PGAMain"),
    ]

    assert [_live_golf_by_name(bundle) for bundle in bundles] == [{"Jon Rahm": None}, {"Jon Rahm": None}]
    assert session.timeouts == [5]
    assert _live_golf_log(caplog) == [f"live golf omitted: {reason}"]


def test_every_golf_sport_of_a_build_shares_one_fetch(collect_golf) -> None:
    session = _DataGolfSession(live_golf_body(live_golf_payload(golfer_record("Rahm, Jon", 10003))))
    live_golf = _fetching(session)

    bundles = [
        collect_golf(["Jon Rahm"], live_golf=live_golf, sport=sport)
        for sport in ("GOLF", "PGAMain", "PGAWeekend", "PGAShowdown", "WeekendGolf")
    ]

    assert [_live_golf_by_name(bundle)["Jon Rahm"]["dg_id"] for bundle in bundles] == [10003] * 5
    assert len(session.timeouts) == 1


def test_a_sport_that_is_not_golf_never_fetches(collect_golf) -> None:
    session = _DataGolfSession(live_golf_body())

    bundle = collect_golf(["Jon Rahm"], live_golf=_fetching(session), sport="NBA")

    assert _live_golf_by_name(bundle) == {"Jon Rahm": None}
    assert session.timeouts == []


def test_production_sources_ask_datagolf_once_with_a_five_second_limit_and_no_retries(
    monkeypatch, caplog, make_dk
) -> None:
    timeouts: list[float] = []

    def get(_session, url, *, params=None, timeout):
        timeouts.append(timeout)
        raise requests.ReadTimeout("read timed out")

    monkeypatch.setattr(requests.Session, "get", get)
    monkeypatch.delenv("DFS_STATE_DIR", raising=False)

    with production_sources(dk=make_dk()) as sources:
        assert sources.live_golf is not None
        assert sources.live_golf.add_to([{"name": "Jon Rahm"}]) == [{"name": "Jon Rahm"}]

    assert timeouts == [5]
    assert _live_golf_log(caplog) == ["live golf omitted: time limit (ReadTimeout: read timed out)"]


def test_a_build_gives_every_sport_one_live_golf_source_and_the_next_build_a_new_one(monkeypatch) -> None:
    handed: list[object] = []

    def fake_collect(*, sport, contest_id, standings_limit, live_golf):
        handed.append(live_golf)
        return {"sport": sport, "contest": {"contest_id": str(contest_id)}}

    monkeypatch.setattr(pipeline, "collect_snapshot", fake_collect)
    monkeypatch.setattr(pipeline, "build_sport_payload", lambda raw_bundle, **_: {})
    monkeypatch.setattr(pipeline, "contract_violations", lambda envelope: [])
    monkeypatch.setattr(pipeline, "validate_v3_envelope", lambda envelope: [])
    monkeypatch.setattr(pipeline, "collect_presence_warnings", lambda envelope: [])

    pipeline.build_snapshot_v3_envelope({"GOLF": 1, "PGAShowdown": 2})
    pipeline.build_snapshot_v3_envelope({"GOLF": 1})

    first, second, third = handed
    assert isinstance(first, LiveGolfSource)
    assert first is second
    assert third is not first


def test_an_exactly_matched_golfer_carries_the_leaderboard_state(collect_golf) -> None:
    field = live_golf_field(golfer_record("Scheffler, Scottie", 10001, current_pos="3", current_score=-7, thru="14"))

    bundle = collect_golf(["Scottie Scheffler"], live_golf=_serving(field))

    assert _live_golf_by_name(bundle) == {
        "Scottie Scheffler": {
            "as_of": _AS_OF,
            "matched_by": "exact",
            "dg_id": 10001,
            "position": "3",
            "score_to_par": -7,
            "today": -3.0,
            "thru": "14",
        }
    }
