from __future__ import annotations

import datetime
import logging
from http.cookiejar import CookieJar
from http.cookies import Morsel
from pathlib import Path
from typing import Any

import pytest
import requests
from requests.cookies import RequestsCookieJar, create_cookie
from requests.models import Response
from requests.sessions import Session

from dk_results.draftkings import DraftKings
from tests.clock_lock import fixed_clock


class _FakeResponse(Response):
    """A real ``requests.Response`` with canned status, headers, body, and JSON."""

    def __init__(
        self,
        *,
        content: bytes = b"",
        headers: dict[str, str] | None = None,
        status_code: int = 200,
        json_data: dict[str, object] | None = None,
    ):
        super().__init__()
        self._content = content
        self.encoding = "utf-8"
        self.status_code = status_code
        self.headers.update(headers or {})
        self.url = "https://example.test"
        self._json = json_data or {}

    def json(self, **_kwargs: object) -> dict[str, object]:
        return self._json


class _CookiesWithoutDict(RequestsCookieJar):
    """A cookie jar without ``get_dict`` (like a plain ``CookieJar``), forcing the per-cookie fallback."""

    def __init__(self) -> None:
        super().__init__()
        self.set("a", "1", domain="example.com", path="/")

    def get_dict(self, domain: str | None = None, path: str | None = None) -> dict[str, str | None]:
        raise AttributeError("get_dict")


class _FakeSession(Session):
    """A real ``requests.Session`` that returns one canned response and records the call."""

    def __init__(self, response: Response):
        super().__init__()
        self._response = response
        self.headers["X"] = "Y"
        self.last: tuple[str, float | None] | None = None

    def get(self, url: str | bytes, params: object = None, **kwargs: Any) -> Response:
        self.last = (str(url), kwargs.get("timeout"))
        return self._response


def test_download_contest_rows_writes_csv(tmp_path):
    csv_bytes = b"col1,col2\n1,2\n"
    response = _FakeResponse(
        content=csv_bytes,
        headers={"Content-Type": "text/csv"},
    )
    dk = DraftKings(session=_FakeSession(response))

    rows = dk.download_contest_rows(
        contest_id=123,
        contest_dir=str(tmp_path),
    )

    expected_path = Path(tmp_path) / "contest-standings-123.csv"
    assert expected_path.exists()
    assert expected_path.read_bytes() == csv_bytes
    assert rows == [["col1", "col2"], ["1", "2"]]


def test_download_salary_csv_creates_directory(tmp_path):
    salary_path = tmp_path / "salary" / "GOLF" / "DKSalaries_GOLF_Saturday.csv"
    response = _FakeResponse(content=b"name,value\n", headers={"Content-Type": "text/csv"})

    dk = DraftKings(session=_FakeSession(response))
    dk.download_salary_csv("GOLF", 1, str(salary_path))

    assert salary_path.exists()
    assert salary_path.read_bytes() == b"name,value\n"


def test_download_salary_csv_for_nfl_early_asks_for_the_nfl_contest_type(tmp_path):
    session = _FakeSession(_FakeResponse(content=b"name,value\n", headers={"Content-Type": "text/csv"}))

    DraftKings(session=session).download_salary_csv("NFLEarly", 2, str(tmp_path / "salaries.csv"))

    assert session.last is not None
    assert session.last[0] == (
        "https://www.draftkings.com/lineup/getavailableplayerscsv?contestTypeId=21&draftGroupId=2"
    )


def test_clone_auth_to_fallbacks_on_cookie_error():
    response = _FakeResponse(json_data={})
    session = _FakeSession(response)
    session.cookies = _CookiesWithoutDict()
    dk = DraftKings(session=session)

    target = Session()
    dk.clone_auth_to(target)

    assert target.headers["X"] == "Y"
    assert target.cookies.get("a") == "1"


def test_clone_auth_to_copies_from_plain_cookiejar_without_get_dict():
    """A stdlib CookieJar has no get_dict; the real AttributeError routes to the per-cookie copy."""
    jar = CookieJar()
    jar.set_cookie(create_cookie("a", "1", domain="example.com", path="/"))
    session = _FakeSession(_FakeResponse(json_data={}))
    session.__dict__["cookies"] = jar

    target = Session()
    DraftKings(session=session).clone_auth_to(target)

    assert target.headers["X"] == "Y"
    assert target.cookies.get("a", domain="example.com") == "1"


def test_clone_auth_to_survives_mapping_cookies_that_hold_no_cookie_objects():
    """Session.cookies set to a plain dict: get_dict and the per-cookie attributes both really fail."""
    session = _FakeSession(_FakeResponse(json_data={}))
    session.__dict__["cookies"] = {"a": "1"}

    target = Session()
    DraftKings(session=session).clone_auth_to(target)

    assert target.headers["X"] == "Y"
    assert len(target.cookies) == 0


def test_get_leaderboard_uses_timeout_and_session():
    response = _FakeResponse(json_data={"ok": True})
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    assert dk.get_leaderboard(123) == {"ok": True}
    assert session.last is not None
    assert "leaderboards" in session.last[0]


def test_get_entry_uses_session():
    response = _FakeResponse(json_data={"entries": []})
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    assert dk.get_entry(1, "abc") == {"entries": []}
    assert session.last is not None
    assert "entries" in session.last[0]


def test_redact_url_for_log_strips_querystring():
    dk = DraftKings(session=_FakeSession(_FakeResponse()))
    redacted = dk._redact_url_for_log("https://example.test/path/to/file.csv?token=abc123&sig=xyz#frag")
    assert redacted == "https://example.test/path/to/file.csv"


def test_download_contest_rows_html_returns_none():
    response = _FakeResponse(headers={"Content-Type": "text/html"})
    response.url = "https://example.test/contest/export?X-Amz-Security-Token=secret-token&X-Amz-Signature=abcdef123456"
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    assert dk.download_contest_rows(1) is None


def test_download_contest_rows_redacts_signed_url_in_logs(caplog):
    response = _FakeResponse(headers={"Content-Type": "text/html"})
    response.url = "https://example.test/contest/export?X-Amz-Security-Token=secret-token&X-Amz-Signature=abcdef123456"
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    with caplog.at_level(logging.DEBUG, logger=dk.logger.name):
        assert dk.download_contest_rows(1) is None

    assert "X-Amz-Security-Token" not in caplog.text
    assert "X-Amz-Signature" not in caplog.text
    assert "url=https://example.test/contest/export" in caplog.text


def test_download_contest_rows_bad_zip_returns_none(caplog):
    response = _FakeResponse(
        headers={"Content-Type": "application/octet-stream"},
        content=b"not-zip",
    )
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    with caplog.at_level(logging.ERROR):
        assert dk.download_contest_rows(1) is None
    (record,) = caplog.records
    assert record.levelno == logging.ERROR
    assert record.getMessage() == "Response was neither CSV nor valid ZIP."
    assert record.exc_info is None


def test_download_contest_rows_zip_reads_csv(tmp_path):
    import io
    import zipfile

    csv_bytes = b"\xef\xbb\xbfcol1,col2\n1,2\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("file.csv", csv_bytes)

    response = _FakeResponse(
        headers={"Content-Type": "application/zip"},
        content=buf.getvalue(),
    )
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    rows = dk.download_contest_rows(1, contest_dir=str(tmp_path))
    assert rows == [["col1", "col2"], ["1", "2"]]


def test_download_contest_rows_warns_on_write_error(monkeypatch):
    csv_bytes = b"col1,col2\n1,2\n"
    response = _FakeResponse(headers={"Content-Type": "text/csv"}, content=csv_bytes)
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    def boom(*_args, **_kwargs):
        raise OSError("nope")

    monkeypatch.setattr("builtins.open", boom)

    rows = dk.download_contest_rows(1, contest_dir="contests")
    assert rows == [["col1", "col2"], ["1", "2"]]


def test_download_salary_csv_raises_on_non_200(tmp_path):
    response = _FakeResponse(status_code=500)
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    with pytest.raises(Exception, match=r"Requests status != 200\. It is: 500"):
        dk.download_salary_csv("NBA", 123, str(tmp_path / "salary.csv"))


def test_download_salary_csv_writes_file(tmp_path):
    response = _FakeResponse(status_code=200, content=b"csv")
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    path = tmp_path / "salary.csv"
    dk.download_salary_csv("NBA", 123, str(path))

    assert path.read_text().strip() == "csv"
    assert session.last is not None
    assert session.last[1] == 15


def test_download_salary_csv_propagates_timeout(tmp_path):
    class TimeoutSession(_FakeSession):
        def get(self, url, params=None, **_kwargs):
            raise requests.Timeout("slow")

    dk = DraftKings(session=TimeoutSession(_FakeResponse()))
    path = tmp_path / "salary.csv"

    with pytest.raises(requests.Timeout):
        dk.download_salary_csv("NBA", 123, str(path))

    assert not path.exists()


def test_clone_auth_to_ignores_cookie_set_errors():
    class TargetCookies(RequestsCookieJar):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        def set(self, name: str, value: str | Morsel[dict[str, str]] | None, **_kwargs: Any) -> None:
            self.calls += 1
            raise TypeError("nope")

    source = Session()
    source.headers["X"] = "Y"
    source.cookies = _CookiesWithoutDict()
    dk = DraftKings(session=source)

    target = Session()
    target_cookies = TargetCookies()
    target.cookies = target_cookies

    dk.clone_auth_to(target)

    assert target.headers["X"] == "Y"
    assert target_cookies.calls == 1


def test_get_contest_detail_uses_session():
    called = {}

    class RaisedResponse(_FakeResponse):
        def raise_for_status(self):
            called["raised"] = True

    class Sess(Session):
        def get(self, url, params=None, **kwargs):
            called["url"] = url
            called["timeout"] = kwargs.get("timeout")
            return RaisedResponse(json_data={"ok": True})

    dk = DraftKings(session=Sess())
    assert dk.get_contest_detail(123) == {"ok": True}
    assert "contests/v1/contests/123" in called["url"]
    assert called["raised"] is True


def test_get_lobby_contests_live_uses_url():
    called = {}

    class RaisedResponse(_FakeResponse):
        def raise_for_status(self):
            called["raised"] = True

    class Sess(Session):
        def get(self, url, params=None, **kwargs):
            called["url"] = url
            called["timeout"] = kwargs.get("timeout")
            return RaisedResponse(json_data={"ok": True})

    dk = DraftKings(session=Sess())
    assert dk.get_lobby_contests("NBA", live=True) == {"ok": True}
    assert "getlivecontests" in called["url"]


def test_get_draftables_reads_draft_group_without_authenticating(anonymous_lobby):
    payload = {"draftables": [], "competitions": []}
    anonymous_lobby(payload)
    seen = {}
    stubbed_get = Session.get

    def _recording_get(self, url, *args, **kwargs):
        seen["url"] = url
        seen["is_client_session"] = self is authed
        seen["cookies"] = self.cookies.get_dict()
        seen["has_authorization"] = "Authorization" in self.headers
        seen["extra_kwargs"] = set(kwargs)
        return stubbed_get(self, url, *args, **kwargs)

    authed = Session()
    authed.cookies.set("auth", "secret", domain="draftkings.com", path="/")
    authed.headers["Authorization"] = "Bearer secret"

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(Session, "get", _recording_get)
        dk = DraftKings(session=authed)
        assert dk.get_draftables(154161) == payload

    assert seen == {
        "url": "https://api.draftkings.com/draftgroups/v1/draftgroups/154161/draftables",
        "is_client_session": False,
        "cookies": {},
        "has_authorization": False,
        "extra_kwargs": {"timeout"},
    }


def test_download_contest_rows_empty_zip_returns_none():
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w"):
        pass

    response = _FakeResponse(
        headers={"Content-Type": "application/zip"},
        content=buf.getvalue(),
    )
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    assert dk.download_contest_rows(1) is None


def test_download_salary_csv_logs_structured_events(tmp_path, caplog):
    response = _FakeResponse(status_code=200, content=b"name,salary\nPlayer A,7000\n")
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    filename = str(tmp_path / "DKSalaries_GOLF_Sunday.csv")
    with caplog.at_level(logging.DEBUG, logger=dk.logger.name):
        dk.download_salary_csv("GOLF", 146727, filename)

    messages = [r.message for r in caplog.records]
    assert any("contest_types" in m and "type_id=9" in m for m in messages)
    assert not any("CONTEST_TYPES" in m for m in messages)
    assert not any("salary_write" in m for m in messages)
    assert not any("Writing r.text" in m for m in messages)


def test_download_contest_rows_logs_standings_extract(tmp_path, caplog):
    import io
    import zipfile

    csv_bytes = b"col1,col2\n1,2\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("standings.csv", csv_bytes)

    response = _FakeResponse(
        headers={"Content-Type": "application/zip"},
        content=buf.getvalue(),
    )
    session = _FakeSession(response)
    dk = DraftKings(session=session)

    with caplog.at_level(logging.DEBUG, logger=dk.logger.name):
        dk.download_contest_rows(123, contest_dir=str(tmp_path))

    messages = [r.message for r in caplog.records]
    assert not any("standings_extract" in m for m in messages)
    assert not any(m.startswith("extracted:") for m in messages)


class _PostSession(_FakeSession):
    def __init__(self, response: Response):
        super().__init__(response)
        self.posted: dict[str, Any] = {}

    def post(self, url: str | bytes, data: Any = None, json: Any = None, **kwargs: Any) -> Response:
        self.posted = {"url": str(url), "json": json, **kwargs}
        return self._response


def test_get_entries_posts_both_keys_once_without_following_redirects():
    session = _PostSession(_FakeResponse(json_data={"entries": []}))
    dk = DraftKings(session=session)
    moment = datetime.datetime(2027, 1, 2, 12, 0, tzinfo=datetime.UTC)

    with fixed_clock(moment):
        assert dk.get_entries(77, ["101", "202"], timeout=9) == {"entries": []}

    assert session.posted == {
        "url": "https://api.draftkings.com/scores/v2/entries/77/101,202?format=json&embed=roster",
        "json": {"idList": ["101", "202"], "reqTs": int(moment.timestamp() * 1000), "draftGroupId": 77},
        "headers": {"Accept": "application/json", "Content-Type": "application/json"},
        "timeout": 9,
        "allow_redirects": False,
    }


def test_get_entries_raises_on_a_rejected_request():
    dk = DraftKings(session=_PostSession(_FakeResponse(status_code=400)))

    with fixed_clock(datetime.datetime(2027, 1, 2, 12, 0, tzinfo=datetime.UTC)), pytest.raises(requests.HTTPError):
        dk.get_entries(77, ["101", "202"])
