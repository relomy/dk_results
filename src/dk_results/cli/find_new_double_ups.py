"""Find new double ups and print out a message when a new one is found."""

import argparse
import logging
import sys
from collections.abc import Collection, Generator, Mapping
from contextlib import contextmanager
from os import getenv

from dfs_common import state
from dfs_common.discord import WebhookSender
from requests.cookies import RequestsCookieJar

from dk_results.config import load_and_apply_settings
from dk_results.discord_announcements import build_double_up_found_announcement
from dk_results.domain.contest import Contest
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.lobby.contest_filter import filter_double_ups, largest_double_up_per_draft_group
from dk_results.lobby.draft_group_filter import load_stored_draft_groups
from dk_results.lobby.fetch import DEFAULT_HEADERS, LOBBY_URL_TEMPLATE, get_dk_lobby, requests_fetch_json
from dk_results.lobby.parsing import build_draft_group_start_map
from dk_results.logging import configure_logging
from dk_results.persistence.contestdatabase import ContestDatabase
from dk_results.run_marker import mark_success

logger = logging.getLogger(__name__)

MAX_ENTRY_FEE = 50


class UnknownSportError(Exception):
    """Raised when a requested sport has no matching Sport subclass."""


class LobbyReadError(Exception):
    """One sport's lobby read failed; the cause says how."""


def _format_new_double_ups_log(contests: list[Contest]) -> str:
    """Format the operator log line for newly discovered contests (not sent to Discord)."""
    return "\n".join(
        f"New dub found! [{c.start_dt:%Y-%m-%d}] Name: {c.name} ID: {c.id} "
        f"Entry Fee: {c.entry_fee} Entries: {c.entries}"
        for c in contests
    )


def send_discord_notification(bot: WebhookSender | None, sport_name: str, contests: list[Contest]) -> None:
    """Send a new-double-up-found notification to Discord for a specific sport.

    Gated by ``build_double_up_found_announcement``: a sport not in the shared
    role map gets no announcement at all — intentional, existing behavior.
    """
    if bot is None:
        return
    message = build_double_up_found_announcement(sport_name, contests)
    if message is None:
        return
    bot.send_message(message)


def set_quiet_verbosity() -> None:
    """Set logger verbosity to INFO level."""
    logger.setLevel(logging.INFO)


def parse_args(choices: Mapping[str, type[Sport]]) -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "-s",
        "--sport",
        choices=choices,
        required=True,
        help="Type of contest",
        nargs="+",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="Decrease verbosity")
    return parser.parse_args()


def _find_fallback_double_ups(
    sport: type[Sport],
    contests: list[Contest],
    double_ups: list[Contest],
    draft_groups: list[int],
    stored_draft_groups: Collection[int],
) -> list[Contest]:
    """The largest smaller double up of each tracked draft group that has none (ADR-0023).

    A draft group with a stored contest never gets one: contests that fill leave the lobby, so
    the largest one left can differ on every run.
    """
    if sport.dub_fallback_min_entries is None:
        return []
    covered = {*stored_draft_groups, *(contest.draft_group for contest in double_ups)}
    return largest_double_up_per_draft_group(
        contests,
        [draft_group for draft_group in draft_groups if draft_group not in covered],
        min_entry_fee=sport.dub_min_entry_fee,
        max_entry_fee=MAX_ENTRY_FEE,
        min_entries=sport.dub_fallback_min_entries,
    )


def _fetch_lobby(*args, **kwargs):
    """Default lobby fetcher: :func:`get_dk_lobby`, looked up at call time."""
    return get_dk_lobby(*args, **kwargs)


@contextmanager
def _lobby_read_errors(sport_name: str) -> Generator[None]:
    """Raise any failure inside as ``sport_name``'s LobbyReadError."""
    try:
        yield
    # get_contests_from_response raises SystemExit for a reply with no Contests.
    except (Exception, SystemExit) as err:
        raise LobbyReadError(sport_name) from err


def process_sport(
    sport_name: str,
    choices: Mapping[str, type[Sport]],
    db: ContestDatabase,
    bot: WebhookSender | None,
    *,
    lobby_cookies=None,
    fetch_lobby=_fetch_lobby,
) -> None:
    """Process contests for a given sport and send Discord notifications.

    ``fetch_lobby`` replaces :func:`get_dk_lobby` (same signature).
    """
    if sport_name not in choices:
        raise UnknownSportError("Could not find matching Sport subclass")

    sport_obj = choices[sport_name]
    primary_sport = sport_obj.get_primary_sport()
    url = LOBBY_URL_TEMPLATE.format(sport=primary_sport)

    db.ensure_schema()
    stored_draft_groups = load_stored_draft_groups(sport_obj, db)

    with _lobby_read_errors(sport_name):
        response_contests, draft_groups, response = fetch_lobby(
            sport_obj,
            url,
            fetch_json=requests_fetch_json,
            headers=DEFAULT_HEADERS,
            cookies=lobby_cookies,
            stored_draft_groups=stored_draft_groups,
        )

    contests = [Contest.from_lobby(c, sport_obj.name) for c in response_contests]
    double_ups = filter_double_ups(
        contests,
        min_entry_fee=sport_obj.dub_min_entry_fee,
        max_entry_fee=MAX_ENTRY_FEE,
        draft_groups=draft_groups,
        min_entries=sport_obj.dub_min_entries,
    )
    double_ups += _find_fallback_double_ups(sport_obj, contests, double_ups, draft_groups, stored_draft_groups)

    allowed_ids = set(draft_groups)
    draft_groups_payload = response.get("DraftGroups", []) if isinstance(response, dict) else []
    start_map = build_draft_group_start_map(draft_groups_payload, allowed_ids)
    if start_map:
        updated_groups = db.sync_draft_group_start_dates(start_map)
        if updated_groups:
            logger.info("updated %d draft_group start_date values", updated_groups)

    new_contest_ids = db.compare_contests(double_ups)
    if new_contest_ids:
        matching_contests = [c for c in contests if c.id in new_contest_ids]
        logger.info(_format_new_double_ups_log(matching_contests))
        db.insert_contests(matching_contests)
        send_discord_notification(bot, sport_obj.name, matching_contests)


def _process_sports(
    sport_names: list[str],
    choices: Mapping[str, type[Sport]],
    db: ContestDatabase,
    bot: WebhookSender | None,
    lobby_cookies: RequestsCookieJar,
) -> None:
    """Process each sport, skipping one whose lobby read fails; exit 1 afterwards if any did."""
    failed = False
    for sport_name in sport_names:
        try:
            process_sport(sport_name, choices, db, bot, lobby_cookies=lobby_cookies)
        except LobbyReadError:
            logger.exception("lobby read failed for %s", sport_name)
            failed = True
    if failed:
        sys.exit(1)


def _init_runtime() -> None:
    """Initialize runtime-only side effects for CLI execution."""
    load_and_apply_settings()
    configure_logging()


def _load_lobby_cookies():
    from dk_results.draftkings.cookies import CookieStore, cookies_to_jar

    return cookies_to_jar(CookieStore().load())


def main() -> None:
    """Main function to find new double ups and send notifications."""
    _init_runtime()

    choices: Mapping[str, type[Sport]] = get_sport_choices()

    webhook = getenv("DISCORD_WEBHOOK")
    if not webhook:
        logger.warning("DISCORD_WEBHOOK is not set. Discord notifications disabled.")
        bot = None
    else:
        bot = WebhookSender(webhook)

    args = parse_args(choices)
    if args.quiet:
        set_quiet_verbosity()

    lobby_cookies = _load_lobby_cookies()

    db = ContestDatabase(str(state.contests_db_path()))
    try:
        db.ensure_schema()
        _process_sports(args.sport, choices, db, bot, lobby_cookies)
    finally:
        db.close()
    # Any failure above raises, so only a run that got through every sport is marked.
    mark_success("find_new_double_ups")


if __name__ == "__main__":
    main()
