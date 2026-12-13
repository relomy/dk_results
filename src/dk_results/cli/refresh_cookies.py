"""Export DraftKings browser cookies and atomically rewrite the cookie pickle.

Run from cron, outside the snapshot feed:

    uv run python refresh_cookies.py
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from dk_results.config import load_and_apply_settings
from dk_results.draftkings.cookies import PICKLE_FILE, get_browser_cookies, write_cookies_pickle_atomic
from dk_results.logging import configure_logging

logger = logging.getLogger(__name__)


def refresh(
    export: Callable[[], list[dict[str, Any]]] = get_browser_cookies,
    write: Callable[[list[dict[str, Any]]], None] = write_cookies_pickle_atomic,
) -> int:
    """Export and persist cookies; return a process exit code."""
    try:
        cookies = export()
        write(cookies)
    except Exception:
        logger.exception("Failed to refresh DraftKings cookies")
        return 1
    logger.info("Refreshed %d DraftKings cookies into %s", len(cookies), PICKLE_FILE)
    return 0


def main() -> int:
    load_and_apply_settings()
    configure_logging()
    return refresh()


if __name__ == "__main__":
    raise SystemExit(main())
