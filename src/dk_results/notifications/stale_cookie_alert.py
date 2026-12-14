"""Once-a-day Discord alert when the DraftKings cookie pickle is missing or has stopped refreshing."""

from __future__ import annotations

import datetime
import logging
from typing import Protocol

from dk_results.draftkings.cookies import EASTERN, STALE_COOKIE_SECONDS, CookieStore, format_eastern
from dk_results.persistence.notification_store import NotificationStore

logger = logging.getLogger(__name__)

# Not a contest: the cookie alert is stored under dk_id 0 to reuse NotificationStore's dedup.
ALERT_DK_ID = 0

MISSING_MESSAGE = (
    "DraftKings cookie file {path} is missing; feed downloads will fail. Run refresh_cookies.py and check its cron."
)
STALE_MESSAGE = (
    "DraftKings cookies have not refreshed since {since}; feed downloads may start failing. "
    "Check the refresh_cookies.py cron."
)


class MessageSender(Protocol):
    def send_message(self, message: str) -> None: ...


def _alert(cookies: CookieStore, now: datetime.datetime) -> tuple[str, str] | None:
    """The (event kind, message) to send, or None while the pickle is fresh."""
    last_refresh = cookies.mtime()
    if last_refresh is None:
        return "cookies_missing", MISSING_MESSAGE.format(path=cookies.path)
    if now.timestamp() - last_refresh <= STALE_COOKIE_SECONDS:
        return None
    return "cookies_stale", STALE_MESSAGE.format(since=format_eastern(last_refresh))


def alert_if_cookies_stale(
    store: NotificationStore,
    sender: MessageSender | None,
    *,
    notifications_enabled: bool,
    cookies: CookieStore,
    now: datetime.datetime,
) -> bool:
    """Alert at most once per Eastern day when the pickle is missing or stale; True when sent."""
    if not notifications_enabled or sender is None:
        return False
    alert = _alert(cookies, now)
    if alert is None:
        return False
    kind, message = alert
    event = f"{kind}:{now.astimezone(EASTERN).date().isoformat()}"
    if store.has_notification(ALERT_DK_ID, event):
        return False
    sender.send_message(message)
    store.record_notification(ALERT_DK_ID, event, now)
    return True
