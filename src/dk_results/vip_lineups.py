from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

import yaml

from dk_results.domain.lineup import normalize_name
from dk_results.domain.slot_listings import SlotListings
from dk_results.entry_requests import EntryPort, EntryRequests, describe_error
from dk_results.paths import repo_file

logger = logging.getLogger(__name__)


# ── Protocol ──────────────────────────────────────────────────────────────────


class DkHttpPort(EntryPort, Protocol):
    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]: ...


# ── Domain types ──────────────────────────────────────────────────────────────


@dataclass
class VipPlayer:
    pos: str
    name: str
    pts: float | str
    salary: int | None
    value: float | str
    ownership: float | str
    rt_proj: str
    pregame_proj: str | float
    time_status: str
    value_icon: str
    stats: str
    # Scorecard facts kept for the snapshot pool; never part of ``to_dict`` (the sheet's shape).
    draftable_id: str | None = None
    rt_proj_raw: Any = None
    time_remaining_raw: Any = None
    time_remaining_unit: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "pos": self.pos,
            "name": self.name,
            "pts": self.pts,
            "salary": self.salary if self.salary is not None else "",
            "value": self.value,
            "ownership": self.ownership,
            "rtProj": self.rt_proj,
            "pregameProj": self.pregame_proj,
            "timeStatus": self.time_status,
            "valueIcon": self.value_icon,
            "stats": self.stats,
        }


@dataclass
class VipLineup:
    user: str
    rank: str
    pts: float | str
    pmr: str
    entry_key: str
    total_salary: int
    players: list[VipPlayer] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "user": self.user,
            "rank": self.rank,
            "pts": self.pts,
            "pmr": self.pmr,
            "entry_key": self.entry_key,
            "salary": self.total_salary,
            "players": [p.to_dict() for p in self.players],
        }


# ── vips.yaml loading ─────────────────────────────────────────────────────────


def load_vips() -> list[str]:
    """Load VIP usernames from vips.yaml at the repository root.

    A path that is not a regular file (missing, directory, FIFO) yields an empty list silently.
    A non-list document or a read/parse error logs one warning and yields an empty list.
    """
    vip_path = repo_file("vips.yaml")
    if not vip_path.is_file():
        return []
    try:
        with open(vip_path) as f:
            vips = yaml.safe_load(f) or []
    except (OSError, ValueError, yaml.YAMLError, KeyError, AttributeError, RecursionError) as error:
        logger.warning("Failed to load vips.yaml from %s: %s; proceeding with empty VIP list.", vip_path, error)
        return []
    if not isinstance(vips, list):
        logger.warning("vips.yaml at %s did not contain a list; treating as empty.", vip_path)
        return []
    return [str(x).strip() for x in vips if str(x).strip()]


# ── vip_entries construction ──────────────────────────────────────────────────


def build_vip_entries(vip_list: list[Any]) -> dict[str, dict[str, Any]]:
    """Convert results.vip_list to the entry-key map consumed by fetch_vip_lineups."""
    entries: dict[str, dict[str, Any]] = {}
    for vip in vip_list:
        if not vip.name or not vip.player_id:
            continue
        entries[vip.name] = {
            "entry_key": vip.player_id,
            "pmr": vip.pmr,
            "rank": vip.rank,
            "pts": vip.pts,
        }
    return entries


# ── Salary helpers ────────────────────────────────────────────────────────────


def _listing_salary(display_name: str, slot: str, slot_listings: SlotListings) -> int | None:
    """The salary of the listing ``display_name`` was drafted from in ``slot``, if the salary file has one."""
    listing = slot_listings.listing(normalize_name(display_name), slot)
    return listing.salary if listing else None


# ── Scorecard parsing ─────────────────────────────────────────────────────────


def _try_float(raw: Any) -> float | None:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _pts_and_value(pts_raw: Any, salary_val: int | None) -> tuple[float | str, float | str]:
    pts_val = _try_float(pts_raw)
    pts: float | str = pts_val if pts_val is not None else pts_raw

    value: float | str = ""
    if salary_val is not None and pts_val:
        try:
            value = pts_val / (salary_val / 1000)
        except ZeroDivisionError:
            pass
    return pts, value


def _resolve_ownership(sc: dict[str, Any]) -> float | str:
    percent = sc.get("percentDrafted")
    return float(percent) / 100 if percent not in (None, "") else ""


def _resolve_scorecard_salary(display_name: str, sc: dict[str, Any], slot_listings: SlotListings) -> int | None:
    salary_val = _listing_salary(display_name, sc.get("rosterPosition", "") or "", slot_listings)
    if salary_val is not None:
        return salary_val
    salary_raw = sc.get("salary")
    if salary_raw in (None, ""):
        return None
    try:
        return int(float(salary_raw))
    except (TypeError, ValueError):
        return None


def _resolve_rt_proj(projection: dict[str, Any]) -> str:
    rt_proj_raw = projection.get("realTimeProjection", "")
    if rt_proj_raw in (None, ""):
        return ""
    try:
        return f"{float(rt_proj_raw):.2f}"
    except (TypeError, ValueError):
        return str(rt_proj_raw)


def _resolve_draftable_id(sc: dict[str, Any]) -> str | None:
    """The row's draftable id, or None for a locked slot (no ``displayName``) or a row without one."""
    raw = sc.get("draftableId")
    if not sc.get("displayName") or raw in (None, ""):
        return None
    return str(raw).strip() or None


def _raw_scorecard_facts(sc: dict[str, Any], projection: dict[str, Any]) -> dict[str, Any]:
    """The unformatted Scorecard values the snapshot pool needs; the sheet never sees them."""
    return {
        "draftable_id": _resolve_draftable_id(sc),
        "rt_proj_raw": projection.get("realTimeProjection"),
        "time_remaining_raw": sc.get("timeRemaining"),
        "time_remaining_unit": str(sc.get("timeRemainingUnit") or ""),
    }


def _build_vip_player(sc: dict[str, Any], slot_listings: SlotListings) -> tuple[VipPlayer, int | None]:
    projection = sc.get("projection", {}) or {}
    display_name = sc.get("displayName", "") or "LOCKED 🔒"
    salary_val = _resolve_scorecard_salary(display_name, sc, slot_listings)
    pts, value = _pts_and_value(sc.get("score", "") or "", salary_val)

    player = VipPlayer(
        pos=sc.get("rosterPosition", "") or "",
        name=display_name,
        pts=pts,
        salary=salary_val,
        value=value,
        ownership=_resolve_ownership(sc),
        rt_proj=_resolve_rt_proj(projection),
        pregame_proj=projection.get("pregameProjection", ""),
        time_status=str(sc.get("timeRemaining", "") or ""),
        value_icon=projection.get("valueIcon", "") or "",
        stats=sc.get("statsDescription", "") or "",
        **_raw_scorecard_facts(sc, projection),
    )
    return player, salary_val


def _parse_scorecard(
    scorecard_js: dict[str, Any],
    slot_listings: SlotListings,
) -> tuple[list[VipPlayer], int]:
    entries = scorecard_js.get("entries", [])
    if not entries:
        return [], 0
    roster = entries[0].get("roster", {})
    scorecards = roster.get("scorecards", [])

    players: list[VipPlayer] = []
    total_salary = 0
    for sc in scorecards:
        player, salary_val = _build_vip_player(sc, slot_listings)
        players.append(player)
        if salary_val is not None:
            total_salary += salary_val

    return players, total_salary


# ── Worker ────────────────────────────────────────────────────────────────────


def _coerce_pts(pts_raw: Any) -> float | str:
    pts_val = _try_float(pts_raw)
    return pts_val if pts_val is not None else str(pts_raw)


def _entry_key(user_dict: dict[str, Any]) -> str:
    return str(user_dict.get("entryKey") or user_dict.get("entry_key") or "")


def _vip_lineup(
    user_dict: dict[str, Any], answer: dict[str, Any] | Exception, slot_listings: SlotListings
) -> VipLineup | None:
    """The lineup an entry's answer holds; raises the request's error when that is the answer."""
    if isinstance(answer, Exception):
        raise answer
    players, total_salary = _parse_scorecard(answer, slot_listings)
    if not players:
        return None

    return VipLineup(
        user=user_dict.get("userName", ""),
        rank=str(user_dict.get("rank", "")),
        pts=_coerce_pts(user_dict.get("fantasyPoints", "") or user_dict.get("pts", "")),
        pmr=str(user_dict.get("timeRemaining", "") or user_dict.get("pmr", "")),
        entry_key=_entry_key(user_dict),
        total_salary=total_salary,
        players=players,
    )


# ── Public interface ──────────────────────────────────────────────────────────


def _user_from_vip_entry(vip_name: str, entry_data: Any) -> dict[str, Any] | None:
    if isinstance(entry_data, dict):
        entry_key = entry_data.get("entry_key") or entry_data.get("entryKey")
        pmr = entry_data.get("pmr", "")
        rank = entry_data.get("rank", "")
        pts = entry_data.get("pts", "")
    else:
        entry_key = entry_data
        pmr = rank = pts = ""
    if not entry_key:
        return None
    return {
        "userName": vip_name,
        "entryKey": entry_key,
        "timeRemaining": pmr,
        "rank": rank,
        "fantasyPoints": pts,
    }


def _resolve_users_to_fetch(
    contest_id: int,
    http: DkHttpPort,
    vips: list[str] | None,
    vip_entries: dict[str, dict[str, Any]] | None,
    timeout: int | None,
) -> list[dict[str, Any]]:
    if vip_entries:
        users = (_user_from_vip_entry(name, data) for name, data in vip_entries.items())
        return [u for u in users if u is not None]

    lb = http.get_leaderboard(contest_id, timeout=timeout)
    vip_set = set(vips or [])
    return [u for u in lb.get("leaderBoard", []) if u.get("userName") in vip_set]


def _log_fetch_failure(error: Exception) -> None:
    """Log one VIP's failed fetch without a traceback (one bad VIP is normal); never raises.

    Only the error's type and status: its message can carry the URL, which names the entry.
    """
    try:
        logger.error("Failed fetching a VIP lineup: %s", describe_error(error))
    except Exception:
        pass


def _run_vip_fetches(
    entry_requests: EntryRequests,
    users_to_fetch: list[dict[str, Any]],
    slot_listings: SlotListings,
    max_workers: int,
) -> tuple[list[VipLineup], int, int]:
    users = {_entry_key(u): u for u in users_to_fetch if _entry_key(u)}
    lineups: list[VipLineup] = []
    missing_roster = len(users_to_fetch) - len(users)
    failures = 0

    for key, answer in entry_requests.fetch_all(list(users), max_workers=max_workers):
        user = users[key].get("userName", "<unknown>")
        fetch_error: Exception | None = None
        try:
            if (lineup := _vip_lineup(users[key], answer, slot_listings)) is None:
                missing_roster += 1
                logger.debug("VIP %s had no roster data", user)
            else:
                lineups.append(lineup)
        except Exception as error:
            failures += 1
            fetch_error = error
        if fetch_error is not None:
            _log_fetch_failure(fetch_error)

    return lineups, missing_roster, failures


def fetch_vip_lineups(
    contest_id: int,
    draft_group: int,
    http: DkHttpPort,
    *,
    vips: list[str] | None = None,
    vip_entries: dict[str, dict[str, Any]] | None = None,
    slot_listings: SlotListings,
    timeout: int | None = None,
    max_workers: int = 8,
    entry_requests: EntryRequests | None = None,
) -> list[VipLineup]:
    """
    Fetch VIP lineups concurrently and return typed VipLineup objects.

    Provide vip_entries (name -> {entry_key, pmr, rank, pts}) when entry keys are
    already known from standings. Otherwise provide vips (list of usernames) and
    the leaderboard is queried and filtered. ``entry_requests`` decides how the
    entries are asked for, with its own timeout; without one each is a single request.
    """
    users_to_fetch = _resolve_users_to_fetch(contest_id, http, vips, vip_entries, timeout)
    if not users_to_fetch:
        return []

    entry_requests = entry_requests or EntryRequests(http, draft_group, contest_id=contest_id, timeout=timeout)
    lineups, missing_roster, failures = _run_vip_fetches(entry_requests, users_to_fetch, slot_listings, max_workers)

    logger.info(
        "vip_lineups_fetch contest_id=%s draft_group=%s requested=%d found=%d missing_roster=%d failures=%d",
        contest_id,
        draft_group,
        len(users_to_fetch),
        len(lineups),
        missing_roster,
        failures,
    )
    return lineups


# ── Scorecard facts for the snapshot pool ─────────────────────────────────────


def stats_text_by_name(payloads: Mapping[str, dict[str, Any]], slot_listings: SlotListings) -> dict[str, str]:
    """Each player's stat line on these entry payloads (entry key -> single-entry response), by player name.

    The names and the rules are ``scorecard_facts_by_name``'s; nothing about the entries' owners is read.
    """
    rosters = [_parse_scorecard(payloads[key], slot_listings)[0] for key in sorted(payloads)]
    return _stats_texts(_facts_by_name(rosters))


def _stats_texts(facts: Mapping[str, Mapping[str, Any]]) -> dict[str, str]:
    return {name: fields["stats_text"] for name, fields in facts.items() if "stats_text" in fields}


def stats_text_of(lineups: list[VipLineup]) -> dict[str, str]:
    """Each player's stat line on these lineups, by player name."""
    return _stats_texts(scorecard_facts_by_name(lineups))


VALUE_ICONS = frozenset({"fire", "ice"})
PMR_UNIT = "PMR"


def _finite_number(raw: Any) -> float | int | None:
    """A JSON number, or a numeric string, as sent; None for blank, bool, non-numeric or non-finite."""
    if isinstance(raw, bool) or raw in (None, ""):
        return None
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return raw if isinstance(raw, (int, float)) else number


def _player_facts(player: VipPlayer) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    if player.stats:
        facts["stats_text"] = player.stats
    if player.value_icon in VALUE_ICONS:
        facts["value_icon"] = player.value_icon
    rt_projection = _finite_number(player.rt_proj_raw)
    if rt_projection is not None:
        facts["rt_projection"] = rt_projection
    minutes = _finite_number(player.time_remaining_raw)
    if minutes is not None and player.time_remaining_unit == PMR_UNIT:
        facts["time_remaining_minutes"] = minutes
    return facts


def _by_entry_key(lineups: list[VipLineup]) -> list[list[VipPlayer]]:
    return [lineup.players for lineup in sorted(lineups, key=lambda lineup: lineup.entry_key)]


def _merged_player_facts(
    rosters: list[list[VipPlayer]], key_of: Callable[[VipPlayer], str]
) -> dict[str, dict[str, Any]]:
    """Pool facts per ``key_of`` key, read in roster order with the first non-empty value per field.

    Locked slots and rows without a draftable id are skipped.
    """
    facts_by_key: dict[str, dict[str, Any]] = {}
    for players in rosters:
        for player in players:
            if player.draftable_id is None:
                continue
            merged = facts_by_key.setdefault(key_of(player), {})
            for field_name, value in _player_facts(player).items():
                merged.setdefault(field_name, value)
    return {key: facts for key, facts in facts_by_key.items() if facts}


def scorecard_facts_by_draftable_id(lineups: list[VipLineup]) -> dict[str, dict[str, Any]]:
    """Map draftable id to the pool facts its held player carries on the VIP Scorecards.

    Lineups are read in ascending entry key order and the first non-empty value per
    field wins, so the result does not depend on the concurrent fetch order.
    """
    return _merged_player_facts(_by_entry_key(lineups), lambda player: str(player.draftable_id))


def _names_shared_within_a_lineup(rosters: list[list[VipPlayer]]) -> set[str]:
    shared: set[str] = set()
    for players in rosters:
        names = [normalize_name(player.name) for player in players if player.draftable_id is not None]
        shared.update(name for name in names if names.count(name) > 1)
    return shared


def _facts_by_name(rosters: list[list[VipPlayer]]) -> dict[str, dict[str, Any]]:
    ambiguous = _names_shared_within_a_lineup(rosters)
    facts_by_name = _merged_player_facts(rosters, lambda player: normalize_name(player.name))
    return {name: facts for name, facts in facts_by_name.items() if name not in ambiguous}


def scorecard_facts_by_name(lineups: list[VipLineup]) -> dict[str, dict[str, Any]]:
    """Map player name to the pool facts, whichever roster slot (draftable id) a Scorecard holds them in.

    Same merge rule as ``scorecard_facts_by_draftable_id``; locked slots and rows without an id are skipped.
    The name is accent-stripped, as the salary file's pool names are. A lineup holds
    a person once, so a name two of its rows share is two people: it is omitted.
    """
    return _facts_by_name(_by_entry_key(lineups))
