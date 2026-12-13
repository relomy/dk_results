import logging
import pickle
import sqlite3

import pytest

from dk_results.cli import refresh_cookies
from dk_results.draftkings import cookies as cookies_module
from dk_results.notifications.stale_cookie_alert import alert_if_cookies_stale
from dk_results.persistence.notification_store import NotificationStore

COOKIE = {"name": "a", "value": "b", "domain": ".draftkings.com", "path": "/", "expires": None, "secure": True}
HOUR = 3600.0


class FakeSender:
    def __init__(self):
        self.messages = []

    def send_message(self, message):
        self.messages.append(message)


def _pickle(tmp_path, mtime):
    path = tmp_path / "c.pkl"
    path.write_bytes(pickle.dumps([COOKIE]))
    import os

    os.utime(path, (mtime, mtime))
    return str(path)


def test_stale_pickle_is_used_without_export(tmp_path, monkeypatch, caplog):
    def boom(*_a, **_k):
        raise AssertionError("export must not run")

    monkeypatch.setattr(cookies_module, "_export_browser_cookies", boom)
    path = _pickle(tmp_path, 1_000_000.0)
    with caplog.at_level(logging.WARNING):
        loaded = cookies_module.load_cookies_without_export(path, clock=lambda: 1_000_000.0 + 3 * HOUR)
    assert loaded == [COOKIE]
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "DraftKings cookies are stale (3.0h old" in warnings[0].getMessage()


def test_fresh_pickle_does_not_warn(tmp_path, caplog):
    path = _pickle(tmp_path, 1_000_000.0)
    with caplog.at_level(logging.WARNING):
        cookies_module.load_cookies_without_export(path, clock=lambda: 1_000_000.0 + HOUR)
    assert not caplog.records


def test_missing_pickle_names_refresh_script(tmp_path):
    with pytest.raises(cookies_module.CookiesNotRefreshedError, match=r"refresh_cookies\.py"):
        cookies_module.load_cookies_without_export(str(tmp_path / "none.pkl"))


def test_stale_alert_sent_once_per_day_across_runs(tmp_path):
    db = tmp_path / "n.db"
    sender = FakeSender()
    now = 1_700_000_000.0
    results = []
    for _ in range(2):
        conn = sqlite3.connect(db)
        sent = alert_if_cookies_stale(NotificationStore(conn), sender, clock=lambda: now, mtime=lambda: now - 3 * HOUR)
        conn.close()
        results.append(sent)
    assert results == [True, False]
    assert len(sender.messages) == 1
    assert "have not refreshed since" in sender.messages[0]
    assert "may start failing" in sender.messages[0]


def test_fresh_pickle_sends_no_alert(tmp_path):
    sender = FakeSender()
    conn = sqlite3.connect(tmp_path / "n.db")
    assert not alert_if_cookies_stale(NotificationStore(conn), sender, clock=lambda: 5000.0, mtime=lambda: 4000.0)
    assert sender.messages == []


def test_refresh_writes_pickle_atomically(tmp_path):
    target = tmp_path / "c.pkl"
    target.write_bytes(pickle.dumps(["old"]))
    cookies_module.write_cookies_pickle_atomic([COOKIE], str(target))
    assert pickle.loads(target.read_bytes()) == [COOKIE]
    assert [p.name for p in tmp_path.iterdir()] == ["c.pkl"]


def test_failed_write_keeps_old_pickle(tmp_path, monkeypatch):
    target = tmp_path / "c.pkl"
    target.write_bytes(pickle.dumps(["old"]))
    monkeypatch.setattr(cookies_module.pickle, "dump", lambda *_a: (_ for _ in ()).throw(OSError("disk")))
    with pytest.raises(OSError, match="disk"):
        cookies_module.write_cookies_pickle_atomic([COOKIE], str(target))
    assert pickle.loads(target.read_bytes()) == ["old"]
    assert [p.name for p in tmp_path.iterdir()] == ["c.pkl"]


def test_refresh_fails_loudly_when_export_fails(caplog):
    def export():
        raise RuntimeError("yt-dlp failed")

    written = []
    assert refresh_cookies.refresh(export, written.append) == 1
    assert written == []
    assert "Failed to refresh" in caplog.text


def test_refresh_success_writes():
    written = []
    assert refresh_cookies.refresh(lambda: [COOKIE], written.append) == 0
    assert written == [[COOKIE]]
