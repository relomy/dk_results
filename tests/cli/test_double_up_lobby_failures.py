"""One sport's failed lobby read does not stop the other sports, and the run still fails."""

import logging
import sys

import pytest
import requests
from requests.cookies import RequestsCookieJar

from dk_results.cli import find_new_double_ups as find_mod
from dk_results.lobby.fetch import LobbyResponseError


@pytest.mark.parametrize(
    "failure",
    [
        LobbyResponseError("DraftKings lobby reply is not JSON: status=503"),
        requests.Timeout("slow"),
        KeyError("DraftGroups"),
    ],
    ids=["non-json", "timeout", "json-without-draft-groups"],
)
def test_failed_sport_is_logged_and_the_rest_still_run(monkeypatch, tmp_path, caplog, failure):
    read: list[str] = []
    marked: list[str] = []

    def fake_get_dk_lobby(sport, _url, **_kwargs):
        read.append(sport.name)
        if sport.name == "NBA":
            raise failure
        return [], [], {"DraftGroups": []}

    monkeypatch.setattr(find_mod, "get_dk_lobby", fake_get_dk_lobby)
    monkeypatch.setattr(find_mod, "_load_lobby_cookies", RequestsCookieJar)
    monkeypatch.setattr(find_mod, "_init_runtime", lambda: None)
    monkeypatch.setattr(find_mod, "mark_success", marked.append)
    monkeypatch.setenv("DFS_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("DISCORD_WEBHOOK", "")
    monkeypatch.setattr(sys, "argv", ["prog", "-s", "NBA", "NFL"])

    with pytest.raises(SystemExit) as exited:
        find_mod.main()

    assert exited.value.code == 1
    assert read == ["NBA", "NFL"]
    assert marked == []
    [record] = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert record.getMessage() == "lobby read failed for NBA"
    assert record.exc_info is not None
    assert record.exc_info[1] is not None
    assert record.exc_info[1].__cause__ is failure
