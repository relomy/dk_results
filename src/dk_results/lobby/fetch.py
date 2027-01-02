from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

import requests
from requests.cookies import RequestsCookieJar

from dk_results.domain.sport import Sport
from dk_results.draftkings import DraftKings
from dk_results.lobby.draft_group_filter import (
    SkippedDraftGroup,
    get_featured_draft_group_ids,
    select_draft_groups,
)
from dk_results.lobby.parsing import get_contests_from_response
from dk_results.lobby.showdown_overlap import ShowdownGame, started_games

LOBBY_URL_TEMPLATE = "https://www.draftkings.com/lobby/getcontests?sport={sport}"
LIVE_LOBBY_URL_TEMPLATE = "https://www.draftkings.com/lobby/getlivecontests?sport={sport}"

DEFAULT_HEADERS = {
    "Accept": "*/*",
    "Accept-Encoding": "gzip, deflate, sdch",
    "Accept-Language": "en-US,en;q=0.8",
    "Cache-Control": "no-cache",
    "Connection": "keep-alive",
    "Host": "www.draftkings.com",
    "Pragma": "no-cache",
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_10_5) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/48.0.2564.97 Safari/537.36"
    ),
    "X-Requested-With": "XMLHttpRequest",
}

FetchJson = Callable[[str, Mapping[str, str], RequestsCookieJar | None], Any]


class LobbyResponseError(Exception):
    """DraftKings answered a lobby read with something that is not JSON."""


def requests_fetch_json(
    url: str,
    headers: Mapping[str, str],
    cookies: RequestsCookieJar | None,
) -> Any:
    """Default lobby JSON fetch using requests; a non-JSON reply raises LobbyResponseError."""
    response = requests.get(url, headers=headers, cookies=cookies, timeout=15)
    try:
        return response.json()
    except requests.exceptions.JSONDecodeError:
        # Only what DraftKings sent: never the cookies or request headers.
        raise LobbyResponseError(
            f"DraftKings lobby reply is not JSON: url={url} status={response.status_code} "
            f"content_type={response.headers.get('Content-Type')!r} body={response.text[:200]!r}"
        ) from None


def _load_started_games(sport: type[Sport], fetch_live: Callable[[], Any]) -> list[ShowdownGame]:
    """The sport's started games, or none (and no request) for a sport without an overlap rule.

    Call it after the upcoming lobby is read: a game starting in between is then in at least one.
    A failed read raises, so a run never decides overlap without the started games.
    """
    if sport.min_start_gap is None:
        return []
    return started_games(get_contests_from_response(fetch_live()), sport.contest_restraint_game_type_id)


def get_dk_lobby(
    sport: type[Sport],
    url: str,
    *,
    fetch_json: FetchJson = requests_fetch_json,
    headers: Mapping[str, str] | None = None,
    cookies: RequestsCookieJar | None = None,
    stored_draft_groups: Collection[int] = frozenset(),
) -> tuple[list[dict[str, Any]], list[int], dict[str, Any] | list[Any]]:
    """Get contests + filtered draft groups from DK lobby endpoint.

    ``cookies`` go to ``url`` only; the live lobby read is anonymous (ADR-0009).
    ``stored_draft_groups`` are the sport's draft groups with a stored contest (ADR-0023).
    """
    active_headers = headers or DEFAULT_HEADERS
    response = fetch_json(url, active_headers, cookies)
    contests = get_contests_from_response(response)
    live_url = LIVE_LOBBY_URL_TEMPLATE.format(sport=sport.get_primary_sport())
    started = _load_started_games(sport, lambda: fetch_json(live_url, active_headers, None))
    selection = select_draft_groups(
        response["DraftGroups"], sport, started=started, stored_draft_groups=stored_draft_groups
    )
    return contests, selection.eligible, response


def get_lobby_response(
    sport: str,
    *,
    live: bool = False,
    dk_client: DraftKings | None = None,
) -> dict[str, Any] | list[dict[str, Any]]:
    """Fetch raw lobby response via DraftKings client (used by dkcontests).

    Lobby reads are unauthenticated (ADR-0009): when no client is injected we
    construct one over a plain ``requests.Session`` so no ``AuthSession`` /
    ``CookieStore`` (cookie pickle) work happens. A caller that genuinely
    needs an authenticated lobby read passes ``dk_client=DraftKings()``.
    """
    client = dk_client or DraftKings(session=requests.Session())
    return client.get_lobby_contests(sport, live=live)


@dataclass(frozen=True)
class SportClassContests:
    """A sport class's tracked lobby contests, its skipped draft groups and its featured draft groups."""

    contests: list[dict[str, Any]]
    featured_draft_group_ids: set[int]
    skipped: list[SkippedDraftGroup] = field(default_factory=list)
    named: Collection[int] = ()
    not_in_lobby: list[int] = field(default_factory=list)

    def report(self) -> str:
        """What ``dkcontests`` prints about named and skipped draft groups."""
        lines = [f"Warning: draft group {dg} is not in the lobby." for dg in self.not_in_lobby]
        if self.skipped:
            lines.append("Not tracked (--draft-group chooses only the ones named):")
            lines += [f"  {s}{' (included)' if s.draft_group_id in self.named else ''}" for s in self.skipped]
        return "".join(f"{line}\n" for line in lines)


def _anonymous_lobby(sport: str, *, live: bool) -> dict[str, Any] | list[dict[str, Any]]:
    return get_lobby_response(sport, live=live)


def _choose_draft_groups(
    groups: list[dict[str, Any]], eligible: list[int], named: Collection[int]
) -> tuple[set[int], list[int]]:
    """The draft groups to list (``named``, else ``eligible``), and the named ones the lobby lacks."""
    lobby_ids = {group["DraftGroupId"] for group in groups}
    return set(named or eligible), [dg for dg in dict.fromkeys(named) if dg not in lobby_ids]


def load_sport_class_contests(
    sport_cls: type[Sport],
    *,
    stored_draft_groups: Collection[int] = frozenset(),
    draft_groups: Collection[int] = (),
    fetch_lobby: Callable[..., Any] = _anonymous_lobby,
) -> SportClassContests:
    """Fetch a sport class's upcoming lobby contests and narrow them to what production tracks.

    Sport-class mode always lists the anonymous, non-live getcontests lobby
    (ADR-0009); the live lobby only supplies started games for overlap (ADR-0023).
    The draft groups come from the same ``select_draft_groups`` the scheduled job uses, given
    the sport's ``stored_draft_groups``; the skipped ones are returned with their reasons. The
    operator's ``draft_groups``, skipped or not, replace that choice when given.
    """
    response = fetch_lobby(sport_cls.get_primary_sport(), live=False)
    if not isinstance(response, dict) or "DraftGroups" not in response:
        raise SystemExit("Sport-class mode requires getcontests response with DraftGroups.")
    featured_draft_group_ids = get_featured_draft_group_ids(response["DraftGroups"])
    started = _load_started_games(sport_cls, lambda: fetch_lobby(sport_cls.get_primary_sport(), live=True))
    selection = select_draft_groups(
        response["DraftGroups"], sport_cls, started=started, stored_draft_groups=stored_draft_groups
    )
    wanted, not_in_lobby = _choose_draft_groups(response["DraftGroups"], selection.eligible, draft_groups)
    contests = [contest for contest in get_contests_from_response(response) if contest.get("dg") in wanted]
    return SportClassContests(contests, featured_draft_group_ids, selection.skipped, draft_groups, not_in_lobby)
