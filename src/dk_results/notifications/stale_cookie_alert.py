"""Once-a-day Discord alert when the DraftKings cookie pickle has stopped refreshing."""

from __future__ import annotations

import datetime
import logging
from collections.abc import Callable
from typing import Protocol

from dk_results.draftkings.cookies import STALE_COOKIE_SECONDS, cookie_pickle_mtime
from dk_results.persistence.notification_store import NotificationStore

logger = logging.getLogger(__name__)

# NotificationStore keys on (dk_id, event); the alert is not about a contest.
ALERT_DK_ID = 0


class MessageSender(Protocol):
    def send_message(self, message: str) -> None: ...


def alert_if_cookies_stale(
    store: NotificationStore,
    sender: MessageSender | None,
    *,
    clock: Callable[[], float],
    mtime: Callable[[], float | None] = cookie_pickle_mtime,
) -> bool:
    """Send the stale-cookie alert at most once per local day; True when sent."""
    last_refresh = mtime()
    if last_refresh is None or clock() - last_refresh <= STALE_COOKIE_SECONDS:
        return False
    if sender is None:
        return False
    today = datetime.datetime.fromtimestamp(clock()).date().isoformat()
    event = f"cookies_stale:{today}"
    if store.has_notification(ALERT_DK_ID, event):
        return False
    since = datetime.datetime.fromtimestamp(last_refresh).strftime("%Y-%m-%d %H:%M")
    sender.send_message(
        f"DraftKings cookies have not refreshed since {since}; feed downloads may start failing. "
        "Check the refresh_cookies.py cron."
    )
    store.record_notification(ALERT_DK_ID, event)
    return True
