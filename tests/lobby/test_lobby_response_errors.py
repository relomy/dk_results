"""A lobby reply that is not JSON says what DraftKings sent, and nothing that was sent to it."""

import io

import pytest
import requests
from requests.cookies import RequestsCookieJar

from dk_results.lobby.fetch import LobbyResponseError, requests_fetch_json

URL = "https://www.draftkings.com/lobby/getcontests?sport=NBA"


def _response(status: int, content_type: str | None, body: bytes) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.raw = io.BytesIO(body)
    response.encoding = "utf-8"
    if content_type:
        response.headers["Content-Type"] = content_type
    return response


@pytest.mark.parametrize(
    ("status", "content_type", "body", "described"),
    [
        (200, "text/html", b"<html>\nblocked", "status=200 content_type='text/html' body='<html>\\nblocked'"),
        (503, "text/plain", b"Service Unavailable", "status=503 content_type='text/plain' body='Service Unavailable'"),
        (200, None, b"", "status=200 content_type=None body=''"),
        (502, "text/html", b"x" * 200 + b"tail", f"status=502 content_type='text/html' body='{'x' * 200}'"),
    ],
    ids=["status-200", "error-status", "empty-body", "long-body"],
)
def test_non_json_reply_is_described_without_cookies_or_headers(monkeypatch, status, content_type, body, described):
    monkeypatch.setattr("dk_results.lobby.fetch.requests.get", lambda *_a, **_k: _response(status, content_type, body))
    cookies = RequestsCookieJar()
    cookies.set("session", "cookie-secret")

    with pytest.raises(LobbyResponseError) as raised:
        requests_fetch_json(URL, {"X-Token": "header-secret"}, cookies)

    assert str(raised.value) == f"DraftKings lobby reply is not JSON: url={URL} {described}"
