import logging
import pickle

import requests
from requests.cookies import RequestsCookieJar

from .cookies import get_dk_cookies

logger = logging.getLogger(__name__)


class AuthSession:
    """Create and hold an authenticated DraftKings requests.Session, lazily."""

    def __init__(self, *, export_on_miss: bool = False) -> None:
        """``export_on_miss`` lets a manual run fall back to yt-dlp; cron paths leave it off."""
        self._export_on_miss = export_on_miss
        self.session: requests.Session | None = None

    def get_session(self) -> requests.Session:
        """Return the configured requests session, extracting cookies on first use."""
        if self.session is None:
            _, cookies = get_dk_cookies(use_pickle=True, export_on_miss=self._export_on_miss)
            self.session = self.setup_session(cookies)
        return self.session

    def cj_from_pickle(self, filename: str) -> RequestsCookieJar | None:
        """Load a RequestsCookieJar from a pickle file if present."""
        try:
            with open(filename, "rb") as fp:
                return pickle.load(fp)
        except FileNotFoundError as err:
            missing_file = err

        # Logged outside the handler: a missing cookie file is an expected fallback.
        logger.error("File %s not found [%s]", filename, missing_file)
        return None

    def setup_session(self, cookies: RequestsCookieJar) -> requests.Session:
        """Create a requests.Session and populate it with cookies."""
        session = requests.Session()

        for cookie in cookies:
            # if the cookies already exists from a legitimate fresh session, clear them out
            if cookie.name in session.cookies:
                logger.debug("removing %s from 'cookies'", cookie.name)
                cookies.clear(cookie.domain, cookie.path, cookie.name)
            elif not cookie.expires:
                continue

        session.cookies.update(cookies)

        return session
