import sqlite3

from dk_results.notifications.stale_cookie_alert import alert_if_cookies_stale
from dk_results.persistence.notification_store import NotificationStore

STALE_MESSAGE = (
    "DraftKings cookies have not refreshed since 2026-12-12 17:36 EST; feed downloads may start failing. "
    "Check the refresh_cookies.py cron."
)


def _run(db_path, sender, cookies, *, notifications_enabled=True):
    """One feed run: a fresh connection, as each cron process opens its own."""
    conn = sqlite3.connect(db_path)
    try:
        return alert_if_cookies_stale(
            NotificationStore(conn),
            sender,
            notifications_enabled=notifications_enabled,
            cookies=cookies,
            now=cookies.now(),
        )
    finally:
        conn.close()


def test_stale_alert_is_sent_once_per_day_across_runs(tmp_path, sender, make_cookie_store):
    cookies = make_cookie_store(age_hours=3)

    results = [_run(tmp_path / "n.db", sender, cookies) for _ in range(2)]

    assert results == [True, False]
    assert sender.messages == [STALE_MESSAGE]


def test_missing_pickle_alert_is_sent_once_per_day_across_runs(tmp_path, sender, make_cookie_store):
    cookies = make_cookie_store(age_hours=None)

    results = [_run(tmp_path / "n.db", sender, cookies) for _ in range(2)]

    assert results == [True, False]
    expected = (
        f"DraftKings cookie file {cookies.path} is missing; feed downloads will fail. "
        "Run refresh_cookies.py and check its cron."
    )
    assert sender.messages == [expected]


def test_fresh_pickle_sends_no_alert(tmp_path, sender, make_cookie_store):
    assert _run(tmp_path / "n.db", sender, make_cookie_store(age_hours=1)) is False
    assert sender.messages == []


def test_disabled_notifications_send_and_record_nothing(tmp_path, sender, make_cookie_store):
    cookies = make_cookie_store(age_hours=3)

    disabled = _run(tmp_path / "n.db", sender, cookies, notifications_enabled=False)

    assert disabled is False
    assert sender.messages == []
    assert _run(tmp_path / "n.db", sender, cookies) is True
