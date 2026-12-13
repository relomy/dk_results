"""Export DraftKings browser cookies and atomically rewrite the cookie pickle.

Run from cron, outside the snapshot feed (docs/OPERATIONS.md):

    .venv/bin/python refresh_cookies.py

This is the only path that runs yt-dlp; every other DraftKings caller only
reads the pickle (CookieStore.load).
"""

from __future__ import annotations

import logging

from dk_results.config import load_and_apply_settings
from dk_results.draftkings.cookies import CookieStore
from dk_results.logging import configure_logging

logger = logging.getLogger(__name__)


def refresh(store: CookieStore) -> int:
    """Export and persist cookies; return a process exit code."""
    try:
        cookies = store.export_and_save()
    except Exception:
        logger.exception("Failed to refresh DraftKings cookies into %s", store.path)
        return 1
    logger.info("Refreshed %d DraftKings cookies into %s", len(cookies), store.path)
    return 0


def main() -> int:
    load_and_apply_settings()
    configure_logging()
    return refresh(CookieStore())


if __name__ == "__main__":
    raise SystemExit(main())
