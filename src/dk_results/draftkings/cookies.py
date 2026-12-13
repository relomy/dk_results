import logging
import os
import pickle
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from http.cookiejar import Cookie, LoadError, MozillaCookieJar
from pathlib import Path
from typing import Any

from requests.cookies import RequestsCookieJar

from dk_results.paths import repo_file

logger = logging.getLogger(__name__)

# Dedicated to the get_dk_cookies() TTL cache below (a list[dict] of raw cookie
# fields) — distinct from the DraftKings.download_contest_rows cookies_dump_file
# path, which pickles a different shape (a RequestsCookieJar) for debugging and
# is never read back. Sharing a filename between the two would corrupt this cache.
PICKLE_FILE = str(repo_file("dk_auth_cookies.pkl"))

# yt-dlp browser-cookie extraction costs ~4s of CPU; caching for this long lets
# repeated CLI invocations within the window reuse the same cookies instead of
# re-running it every time.
DEFAULT_COOKIE_CACHE_SECONDS = 1800.0

# The cron path never extracts cookies itself; refresh_cookies.py rewrites the
# pickle on its own schedule. A pickle older than this is still used, but loudly.
STALE_COOKIE_SECONDS = 2 * 60 * 60.0


class CookiesNotRefreshedError(RuntimeError):
    """Raised when the cookie pickle is missing and the caller may not export."""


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


def load_cookies_from_pickle(
    filename: str = PICKLE_FILE,
    max_age_seconds: float = DEFAULT_COOKIE_CACHE_SECONDS,
) -> RequestsCookieJar | None:
    """Load pickled cookies if file exists and is within max_age_seconds."""
    path = Path(filename)
    if not path.is_absolute():
        path = repo_file(filename)
    if not path.exists():
        return None
    age = time.time() - path.stat().st_mtime
    if age > max_age_seconds:
        logger.debug("Pickled cookies at %s are stale (%.0fs old); re-extracting", path, age)
        return None
    try:
        with path.open("rb") as f:
            return pickle.load(f)
    except Exception as e:
        logger.warning("Failed to load pickled cookies: %s", e)
    return None


def write_cookies_pickle_atomic(cookies: Iterable[dict[str, Any]], filename: str = PICKLE_FILE) -> None:
    """Write the cookie pickle via a temp file and rename; raises on failure."""
    path = Path(filename)
    if not path.is_absolute():
        path = repo_file(filename)
    fd, temp_name = tempfile.mkstemp(prefix=f"{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            pickle.dump(list(cookies), f)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def save_cookies_to_pickle(cookies: Iterable[dict[str, Any]], filename: str = PICKLE_FILE) -> None:
    """Save cookies to pickle file."""
    try:
        write_cookies_pickle_atomic(cookies, filename)
    except Exception:
        logger.exception("Failed to save cookies")


def cookie_pickle_mtime(filename: str = PICKLE_FILE) -> float | None:
    """Modification time of the cookie pickle, or None when it does not exist."""
    path = Path(filename)
    if not path.is_absolute():
        path = repo_file(filename)
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return None


def load_cookies_without_export(
    filename: str = PICKLE_FILE,
    *,
    clock: Callable[[], float] = time.time,
) -> list[dict[str, Any]]:
    """Read the cookie pickle only, whatever its age; never runs yt-dlp.

    A pickle older than STALE_COOKIE_SECONDS is logged as a WARNING and used.
    A missing or unusable pickle raises CookiesNotRefreshedError.
    """
    mtime = cookie_pickle_mtime(filename)
    if mtime is None:
        raise CookiesNotRefreshedError("No cookie pickle found; run refresh_cookies.py to export the browser cookies")
    age = clock() - mtime
    path = Path(filename)
    if not path.is_absolute():
        path = repo_file(filename)
    try:
        with path.open("rb") as f:
            cookies = pickle.load(f)
    except Exception as exc:
        raise CookiesNotRefreshedError(
            "Cookie pickle is unreadable; run refresh_cookies.py to export the browser cookies"
        ) from exc
    if not _cached_cookies_are_usable(cookies) or not cookies:
        raise CookiesNotRefreshedError(
            "Cookie pickle is malformed; run refresh_cookies.py to export the browser cookies"
        )
    if age > STALE_COOKIE_SECONDS:
        logger.warning(
            "DraftKings cookies are stale (%.1fh old, last refreshed %s); "
            "using them anyway; is refresh_cookies.py running?",
            age / 3600,
            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(mtime)),
        )
    return cookies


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


def _load_usable_cached_cookies() -> Any:
    """Load the cookie cache, dropping it if its shape would crash cookies_to_jar()."""
    cookies = load_cookies_from_pickle()
    if cookies and not _cached_cookies_are_usable(cookies):
        logger.warning("Ignoring malformed cached cookies; re-extracting")
        return None
    return cookies


def _cached_or_exported_cookies(use_pickle: bool, domains: list[str] | None) -> list[dict[str, Any]]:
    cookies = _load_usable_cached_cookies() if use_pickle else None
    if not cookies:
        cookies = get_browser_cookies(domains)
        if use_pickle:
            save_cookies_to_pickle(cookies)
    return cookies


def get_dk_cookies(
    use_pickle: bool = False,
    domains: list[str] | None = None,
    *,
    export_on_miss: bool = True,
) -> tuple[dict[str, str], RequestsCookieJar]:
    """High-level method to get DK cookies (dict + jar), optionally from pickle.

    With ``use_pickle`` and ``export_on_miss=False`` the pickle is only read
    (never refreshed here); see load_cookies_without_export.
    """
    if use_pickle and not export_on_miss:
        cookies = load_cookies_without_export()
    else:
        cookies = _cached_or_exported_cookies(use_pickle, domains)
    return cookies_to_dict(cookies), cookies_to_jar(cookies)
