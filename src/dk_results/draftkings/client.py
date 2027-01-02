# DraftKings HTTP adapter.
from __future__ import annotations

import csv
import datetime
import io
import logging
import os
import time
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

from dk_results import clock

from .session import AuthSession


class SalaryDownloadError(Exception):
    """Raised when the DraftKings salary CSV request returns a non-200 status."""


class DraftKings:
    """
    Thin HTTP client for DraftKings endpoints. Owns an authenticated requests.Session
    created from AuthSession unless a session is provided.
    """

    def __init__(
        self,
        *,
        timeout_sec: int = 15,
        contest_dir: str = "contests",
        session: requests.Session | None = None,
    ) -> None:
        self.session = session or AuthSession().get_session()
        self.timeout_sec = timeout_sec
        self.contest_dir = contest_dir
        self.logger = logging.getLogger(__name__)

    @staticmethod
    def _redact_url_for_log(url: str) -> str:
        """Drop querystring/fragment from URLs before logging."""
        if not url:
            return ""
        parsed = urlsplit(url)
        return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "", ""))

    # -----------------------
    # Utilities
    # -----------------------

    def clone_auth_to(self, target_session: requests.Session) -> None:
        """
        Copy headers and cookies from this client's session to another Session.
        Use in worker threads to avoid sharing the same Session across threads.
        """
        target_session.headers.update(self.session.headers)
        try:
            # set() per name, as update() does, but typed for None values (which unset).
            for name, value in self.session.cookies.get_dict().items():
                target_session.cookies.set(name, value)
        except (AttributeError, TypeError):
            for c in getattr(self.session, "cookies", []):
                try:
                    target_session.cookies.set(c.name, c.value, domain=c.domain, path=c.path)
                except (AttributeError, TypeError):
                    pass

    # -----------------------
    # Public HTTP operations
    # -----------------------

    def get_leaderboard(
        self,
        contest_id: int,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        """
        Fetch the leaderboard JSON for a contest id.
        """
        to = timeout or self.timeout_sec
        sess = session or self.session
        url = f"https://api.draftkings.com/scores/v1/leaderboards/{contest_id}?format=json&embed=leaderboard"
        r = sess.get(url, timeout=to)
        r.raise_for_status()
        return r.json()

    def get_contest_detail(self, dk_id: int, timeout: int | None = None) -> dict[str, Any]:
        """
        Fetch contest detail JSON for a given contest id.
        """
        to = timeout or self.timeout_sec
        url = f"https://api.draftkings.com/contests/v1/contests/{dk_id}?format=json"
        r = self.session.get(url, timeout=to)
        r.raise_for_status()
        return r.json()

    def get_lobby_contests(
        self, sport: str, *, live: bool = False, timeout: int | None = None
    ) -> dict[str, Any] | list[dict[str, Any]]:
        """
        Fetch lobby contests listing for a sport. If live=True, hits the live endpoint.
        Returns the decoded JSON (list or dict depending on DK response shape).
        """
        to = timeout or self.timeout_sec
        live_str = "live" if live else ""
        url = f"https://www.draftkings.com/lobby/get{live_str}contests?sport={sport}"
        r = self.session.get(url, timeout=to)
        r.raise_for_status()
        return r.json()

    def get_draftables(self, draft_group: int, timeout: int | None = None) -> dict[str, Any]:
        """
        Fetch the draftables JSON for a draft group (players and Competitions).
        The endpoint is anonymous (ADR-0009), so the GET goes through a fresh
        plain Session and never carries this client's auth cookies or headers.
        """
        to = timeout or self.timeout_sec
        url = f"https://api.draftkings.com/draftgroups/v1/draftgroups/{draft_group}/draftables"
        with requests.Session() as anonymous:
            r = anonymous.get(url, timeout=to)
        r.raise_for_status()
        return r.json()

    def get_entry(
        self,
        draft_group: int,
        entry_key: str,
        timeout: int | None = None,
        session: requests.Session | None = None,  # <-- NEW
    ) -> dict[str, Any]:
        """
        Fetch a single entry (scorecard/roster) JSON by draft group and entry key.
        """
        to = timeout or self.timeout_sec
        sess = session or self.session  # <-- NEW
        url = f"https://api.draftkings.com/scores/v2/entries/{draft_group}/{entry_key}?format=json&embed=roster"
        r = sess.get(url, timeout=to)
        r.raise_for_status()
        return r.json()

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        """
        Fetch several entries in one request, as DraftKings' contest page does. Only two have been seen to work.
        """
        to = timeout or self.timeout_sec
        sess = session or self.session
        keys = [str(key) for key in entry_keys]
        url = f"https://api.draftkings.com/scores/v2/entries/{draft_group}/{','.join(keys)}?format=json&embed=roster"
        body = {
            "idList": keys,
            "reqTs": int(clock.now(datetime.UTC).timestamp() * 1000),
            "draftGroupId": int(draft_group),
        }
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        r = sess.post(url, json=body, headers=headers, timeout=to, allow_redirects=False)
        r.raise_for_status()
        return r.json()

    def get_contest_entrants_page(
        self,
        contest_id: int,
        page_no: int,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> str:
        """
        Fetch a single entrants page HTML fragment for a contest.
        """
        to = timeout or self.timeout_sec
        sess = session or self.session
        url = f"https://www.draftkings.com/contest/getentrantsmorewithhep?contestId={contest_id}&pageNo={page_no}"
        r = sess.get(url, timeout=to)
        r.raise_for_status()
        return r.text

    def _write_standings_csv_to_disk(self, cdir: str, contest_id: int, content: bytes) -> None:
        os.makedirs(cdir, exist_ok=True)
        csv_path = os.path.join(cdir, f"contest-standings-{contest_id}.csv")
        try:
            with open(csv_path, "wb") as fp:
                fp.write(content)
            self.logger.debug("wrote standings CSV to %s", csv_path)
        except Exception:
            self.logger.warning("Failed to write standings CSV to disk.", exc_info=True)

    def _parse_plain_csv_response(self, r: requests.Response, contest_id: int, cdir: str | None) -> list[list[str]]:
        if cdir:
            self._write_standings_csv_to_disk(cdir, contest_id, r.content)
        csvfile = r.content.decode("utf-8-sig")
        return list(csv.reader(csvfile.splitlines(), delimiter=","))

    def _extract_csv_from_zip(self, content: bytes, cdir: str) -> list[list[str]] | None:
        zip_obj: zipfile.ZipFile | None = None
        try:
            zip_obj = zipfile.ZipFile(io.BytesIO(content))
        except zipfile.BadZipFile:
            pass

        if zip_obj is None:
            self.logger.error("Response was neither CSV nor valid ZIP.")
            return None

        os.makedirs(cdir, exist_ok=True)
        for name in zip_obj.namelist():
            zip_obj.extract(name, cdir)
            with zip_obj.open(name) as csvfile:
                lines = io.TextIOWrapper(csvfile, encoding="utf-8-sig", newline="")
                return list(csv.reader(lines, delimiter=","))

        return None

    def download_contest_rows(
        self,
        contest_id: int,
        *,
        timeout: int = 30,
        contest_dir: str | None = None,
    ) -> list[list[str]] | None:
        """
        Download the full standings CSV (possibly as a ZIP) and return parsed rows.
        Returns None if the response is unexpected HTML.
        """
        cdir = contest_dir if contest_dir is not None else self.contest_dir

        url = f"https://www.draftkings.com/contest/exportfullstandingscsv/{contest_id}"
        started_at = time.monotonic()
        r = self.session.get(url, timeout=timeout)

        ctype = r.headers.get("Content-Type", "")
        safe_url = self._redact_url_for_log(r.url)
        elapsed_ms = int((time.monotonic() - started_at) * 1000)
        self.logger.debug(
            "download_contest_rows contest_id=%s status=%s ctype=%s url=%s elapsed_ms=%d",
            contest_id,
            r.status_code,
            ctype,
            safe_url,
            elapsed_ms,
        )

        if "text/html" in ctype:
            self.logger.warning("Unexpected HTML for contest standings; cannot parse.")
            return None

        if ctype == "text/csv":
            return self._parse_plain_csv_response(r, contest_id, cdir)

        return self._extract_csv_from_zip(r.content, cdir)

    def download_salary_csv(self, sport: str, draft_group: int, filename: str) -> None:
        """Given a filename and CSV URL, request download of CSV file and save to filename."""
        contest_types = {
            "GOLF": 9,  # temporary, decide if i want PGA or GOLF
            "MMA": 7,
            "PGA": 9,
            "PGAWeekend": 9,
            "PGAShowdown": 9,
            "SOC": 10,
            "MLB": 12,
            "NFL": 21,
            "NFLAfternoon": 21,
            "NFLEarly": 21,
            "NFLShowdown": 21,
            "NAS": 24,
            "NBA": 70,
            "NBAShowdown": 70,  # Showdown reuses its sport's Classic type, as NFLShowdown reuses 21
            "CFB": 94,
            "TEN": 106,
            "LOL": 106,
            "XFL": 134,
            "USFL": 204,
        }

        if sport in contest_types:
            self.logger.debug("contest_types sport=%s type_id=%s", sport, contest_types[sport])

        csv_url = f"https://www.draftkings.com/lineup/getavailableplayerscsv?contestTypeId={contest_types[sport]}&draftGroupId={draft_group}"

        # send GET request
        response = self.session.get(csv_url, timeout=self.timeout_sec)

        # if not successful, raise an exception
        if response.status_code != 200:
            raise SalaryDownloadError(f"Requests status != 200. It is: {response.status_code}")

        # dump html to file to avoid multiple requests
        Path(filename).parent.mkdir(parents=True, exist_ok=True)
        with open(filename, "w", encoding="utf-8") as outfile:
            outfile.write(response.text)
