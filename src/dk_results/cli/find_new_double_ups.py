"""Find new double ups and print out a message when a new one is found."""

import argparse
import logging
from collections.abc import Mapping
from os import getenv

from dfs_common import contests, state
from dfs_common.discord import WebhookSender

from dk_results.config import load_and_apply_settings
from dk_results.discord_announcements import build_double_up_found_announcement
from dk_results.domain.contest import Contest
from dk_results.domain.sport import Sport, get_sport_choices
from dk_results.lobby.contest_filter import filter_double_ups
from dk_results.lobby.fetch import DEFAULT_HEADERS, LOBBY_URL_TEMPLATE, get_dk_lobby, requests_fetch_json
from dk_results.lobby.parsing import build_draft_group_start_map
from dk_results.logging import configure_logging
from dk_results.persistence.contestdatabase import ContestDatabase

logger = logging.getLogger(__name__)


class UnknownSportError(Exception):
    """Raised when a requested sport has no matching Sport subclass."""


def _contest_to_row(contest: Contest) -> dict:
    return {
        "dk_id": contest.id,
        "sport": contest.sport,
        "name": contest.name,
        "start_date": contest.start_dt.isoformat(sep=" "),
        "draft_group": contest.draft_group,
        "total_prizes": contest.total_prizes,
        "entries": contest.entries,
        "positions_paid": None,
        "entry_fee": contest.entry_fee,
        "entry_count": contest.entry_count,
        "max_entry_count": contest.max_entry_count,
        "completed": 0,
        "status": None,
    }


def _upsert_contests(items: list[Contest]) -> None:
    contests.upsert_contests(
        state.contests_db_path(),
        [_contest_to_row(contest) for contest in items],
    )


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


def process_sport(
    sport_name: str,
    choices: Mapping[str, type[Sport]],
    db: ContestDatabase,
    bot: WebhookSender | None,
    *,
    lobby_cookies=None,
) -> None:
    """Process contests for a given sport and send Discord notifications."""
    if sport_name not in choices:
        raise UnknownSportError("Could not find matching Sport subclass")

    sport_obj = choices[sport_name]
    primary_sport = sport_obj.get_primary_sport()
    url = LOBBY_URL_TEMPLATE.format(sport=primary_sport)

    response_contests, draft_groups, response = get_dk_lobby(
        sport_obj,
        url,
        fetch_json=requests_fetch_json,
        headers=DEFAULT_HEADERS,
        cookies=lobby_cookies,
    )

    contests = [Contest.from_lobby(c, sport_obj.name) for c in response_contests]
    double_ups = filter_double_ups(
        contests,
        min_entry_fee=sport_obj.dub_min_entry_fee,
        max_entry_fee=50,
        draft_groups=draft_groups,
        min_entries=sport_obj.dub_min_entries,
    )

    db.ensure_schema()
    allowed_ids = set(draft_groups)
    draft_groups_payload = response.get("DraftGroups", []) if isinstance(response, dict) else []
    start_map = build_draft_group_start_map(draft_groups_payload, allowed_ids)
    if start_map:
        updated_groups = db.sync_draft_group_start_dates(start_map)
        if updated_groups:
            logger.info("updated %d draft_group start_date values", updated_groups)
        else:
            logger.debug("no draft_group start_date updates needed")

    new_contest_ids = db.compare_contests(double_ups)
    if new_contest_ids:
        matching_contests = [c for c in contests if c.id in new_contest_ids]
        logger.info(_format_new_double_ups_log(matching_contests))
        _upsert_contests(matching_contests)
        send_discord_notification(bot, sport_obj.name, matching_contests)


def _init_runtime() -> None:
    """Initialize runtime-only side effects for CLI execution."""
    load_and_apply_settings()
    configure_logging()


def _load_lobby_cookies():
    from dk_results.draftkings.cookies import get_dk_cookies

    _, cookies = get_dk_cookies(use_pickle=True, export_on_miss=False)
    return cookies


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

    db_path = str(contests.init_schema(state.contests_db_path()))
    lobby_cookies = _load_lobby_cookies()

    db = ContestDatabase(db_path)
    try:
        for sport_name in args.sport:
            process_sport(sport_name, choices, db, bot, lobby_cookies=lobby_cookies)
    finally:
        db.close()


if __name__ == "__main__":
    main()
