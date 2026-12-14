import datetime
import logging
import os
import pickle
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from http.cookiejar import Cookie, LoadError, MozillaCookieJar
from pathlib import Path
from typing import IO, Any
from zoneinfo import ZoneInfo

from requests.cookies import RequestsCookieJar

from dk_results import clock
from dk_results.paths import repo_file

logger = logging.getLogger(__name__)

# Dedicated to CookieStore below (a list[dict] of raw cookie fields) — distinct
# from the DraftKings.download_contest_rows cookies_dump_file path, which pickles
# a different shape (a RequestsCookieJar) for debugging and is never read back.
# Sharing a filename between the two would corrupt this pickle.
PICKLE_FILE = str(repo_file("dk_auth_cookies.pkl"))

# Only refresh_cookies.py exports cookies (yt-dlp, ~30s on the Pi); every other
# path only reads the pickle. A pickle older than this is still used, but loudly.
STALE_COOKIE_SECONDS = 2 * 60 * 60.0

EASTERN = ZoneInfo("America/New_York")

_RUN_REFRESH = "run refresh_cookies.py to export the browser cookies"


class CookiesNotRefreshedError(RuntimeError):
    """Raised when the cookie pickle is missing or unusable; only refresh_cookies.py writes it."""


def _cookie_to_dict(cookie: Cookie) -> dict[str, Any]:
    return {
        "name": cookie.name,
        "value": cookie.value,
        "domain": cookie.domain,
        "path": cookie.path,
        "expires": cookie.expires or None,
        "secure": cookie.secure,
    }


def _cookie_matches_domain(cookie: Cookie, domain: str) -> bool:
    cookie_domain = cookie.domain.lstrip(".").lower()
    requested_domain = domain.lstrip(".").lower()
    return cookie_domain == requested_domain or cookie_domain.endswith(f".{requested_domain}")


def _profile_path() -> str | None:
    db_path = os.getenv("COOKIES_DB_PATH")
    if not db_path:
        return None
    path = Path(db_path).expanduser()
    if path.name == "Cookies":
        return str(path.parent)
    return str(path)


def _yt_dlp_failure_message(result: subprocess.CompletedProcess[str]) -> str:
    """Turn known yt-dlp failures into actionable, non-sensitive messages."""
    stderr = (result.stderr or "").lower()
    if "no module named" in stderr and "yt_dlp" in stderr:
        return "yt-dlp is not installed"
    if "could not find" in stderr and "cookies database" in stderr:
        return "browser cookie database was not found"
    if any(marker in stderr for marker in ("cannot decrypt", "failed to decrypt", "no key found", "keyring")):
        return "browser cookies could not be decrypted; check browser keyring access"
    return f"yt-dlp failed to export browser cookies (exit code {result.returncode})"


def _export_browser_cookies(browser_spec: str, cookie_file: Path) -> None:
    """Export browser cookies to a temporary Netscape-format file."""
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "yt_dlp",
                "--ignore-errors",
                "--simulate",
                "--cookies-from-browser",
                browser_spec,
                "--cookies",
                str(cookie_file),
                "https://www.draftkings.com/",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise RuntimeError("could not start yt-dlp; check the project environment") from exc

    if not cookie_file.exists():
        raise RuntimeError(_yt_dlp_failure_message(result))


def _load_exported_cookies(cookie_file: Path) -> list[Cookie]:
    """Load cookies from a yt-dlp Netscape-format export."""
    jar = MozillaCookieJar(str(cookie_file))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except (LoadError, OSError, ValueError) as exc:
        raise RuntimeError("yt-dlp produced an invalid browser cookie export") from exc
    return list(jar)


def _filter_cookies(cookies: Iterable[Cookie], domains: list[str]) -> list[dict[str, Any]]:
    """Convert cookies whose domains match the requested domains."""
    return [
        _cookie_to_dict(cookie)
        for cookie in cookies
        if any(_cookie_matches_domain(cookie, domain) for domain in domains)
    ]


def get_browser_cookies(domains: list[str] | None = None) -> list[dict[str, Any]]:
    """Get DraftKings cookies from the configured browser using yt-dlp."""
    if domains is None:
        domains = ["draftkings.com"]

    platform = os.getenv("DK_PLATFORM", "pi").lower()
    browser = "chromium" if platform == "pi" else "chrome"
    profile = _profile_path()
    browser_spec = f"{browser}:{profile}" if profile else browser

    with tempfile.TemporaryDirectory(prefix="dk-yt-dlp-") as temp_dir:
        cookie_file = Path(temp_dir) / "cookies.txt"
        _export_browser_cookies(browser_spec, cookie_file)
        exported_cookies = _load_exported_cookies(cookie_file)

    cookies = _filter_cookies(exported_cookies, domains)
    if not cookies:
        raise RuntimeError("yt-dlp exported no cookies for the requested domains")
    return cookies


def cookies_to_dict(cookies: Iterable[dict[str, Any]]) -> dict[str, str]:
    """Convert browser cookies to a simple {name: value} dict."""
    return {cookie["name"]: cookie["value"] for cookie in cookies}


def cookies_to_jar(cookies: Iterable[dict[str, Any]]) -> RequestsCookieJar:
    """Convert browser cookies to RequestsCookieJar."""
    jar = RequestsCookieJar()
    for cookie in cookies:
        jar.set(
            cookie["name"],
            cookie["value"],
            domain=cookie.get("domain"),
            path=cookie.get("path", "/"),
        )
    return jar


def _cached_cookies_are_usable(cookies: Any) -> bool:
    """Whether a cached cookie list has the shape cookies_to_jar() relies on."""
    return isinstance(cookies, list) and all(
        isinstance(cookie, dict)
        and isinstance(cookie.get("name"), str)
        and "value" in cookie
        and isinstance(cookie.get("domain"), str)
        and bool(cookie["domain"])
        for cookie in cookies
    )


def _resolve_pickle_path(filename: str) -> Path:
    """An absolute filename as given; a relative one under the repository root."""
    path = Path(filename)
    return path if path.is_absolute() else repo_file(filename)


def _eastern_now() -> datetime.datetime:
    return clock.now(EASTERN)


def format_eastern(timestamp: float) -> str:
    """A file timestamp as Eastern wall-clock time, for logs and alerts."""
    return datetime.datetime.fromtimestamp(timestamp, EASTERN).strftime("%Y-%m-%d %H:%M %Z")


def write_cookies_pickle_atomic(
    cookies: Iterable[dict[str, Any]],
    filename: str = PICKLE_FILE,
    *,
    dump: Callable[[Any, IO[bytes]], None] = pickle.dump,
) -> None:
    """Write the cookie pickle via a temp file and rename; raises on failure."""
    path = _resolve_pickle_path(filename)
    fd, temp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            dump(list(cookies), f)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class CookieStore:
    """The DraftKings cookie pickle.

    ``load()`` only reads it and never runs yt-dlp; every DraftKings session
    uses it. ``export_and_save()`` is the one path that runs yt-dlp, from the
    refresh_cookies.py cron job.
    """

    filename: str = PICKLE_FILE
    # A callable, not a value: a store lives across many loads, each checking the pickle's age against the time then.
    now: Callable[[], datetime.datetime] = _eastern_now
    export: Callable[[], list[dict[str, Any]]] = get_browser_cookies
    dump: Callable[[Any, IO[bytes]], None] = pickle.dump

    @property
    def path(self) -> Path:
        return _resolve_pickle_path(self.filename)

    def mtime(self) -> float | None:
        """Modification time of the pickle, or None when it does not exist."""
        try:
            return self.path.stat().st_mtime
        except FileNotFoundError:
            return None

    def load(self) -> list[dict[str, Any]]:
        """Read the pickle, whatever its age.

        A pickle older than STALE_COOKIE_SECONDS logs a WARNING and is still
        used. A missing or unusable pickle raises CookiesNotRefreshedError.
        """
        mtime = self.mtime()
        if mtime is None:
            raise CookiesNotRefreshedError(f"No cookie pickle at {self.path}; {_RUN_REFRESH}")
        try:
            with self.path.open("rb") as f:
                cookies = pickle.load(f)
        except Exception as exc:
            raise CookiesNotRefreshedError(f"Cookie pickle at {self.path} is unreadable; {_RUN_REFRESH}") from exc
        if not cookies or not _cached_cookies_are_usable(cookies):
            raise CookiesNotRefreshedError(f"Cookie pickle at {self.path} is malformed; {_RUN_REFRESH}")
        age = self.now().timestamp() - mtime
        if age > STALE_COOKIE_SECONDS:
            logger.warning(
                "DraftKings cookies are stale (%.1fh old, last refreshed %s); using them anyway; "
                "is refresh_cookies.py running?",
                age / 3600,
                format_eastern(mtime),
            )
        return cookies

    def export_and_save(self) -> list[dict[str, Any]]:
        """Export the browser cookies and atomically rewrite the pickle; raises on failure."""
        cookies = self.export()
        write_cookies_pickle_atomic(cookies, self.filename, dump=self.dump)
        return cookies
