import datetime
import logging
import sqlite3
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import discord
from dfs_common import state
from discord.ext import commands

from dk_results import clock
from dk_results.config import RuntimeSettings, load_runtime_settings
from dk_results.discord_announcements import (
    Card,
    LiveContest,
    UpcomingContest,
    build_live_cards,
    build_upcoming_cards,
)
from dk_results.discord_announcements import sheet_link as _shared_sheet_link
from dk_results.domain.sport import Sport, get_sheet_name, get_sport_choices
from dk_results.logging import configure_logging
from dk_results.notifications.vip_presence import VIP_ABSENT, VIP_PRESENT
from dk_results.notifications.vip_scan import pick_other_draft_groups, pick_upcoming_contest
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase, StandingsCashSnapshot
from dk_results.persistence.notification_store import NotificationStore, VipScan

logger = logging.getLogger(__name__)

COMMAND_PREFIX = "!"
_EASTERN = ZoneInfo("America/New_York")
START_TIME = time.monotonic()


SportType = type[Sport]


def _sheet_link(settings: RuntimeSettings, sheet_title: str | None) -> str | None:
    """Return a Discord-safe Google Sheets link for a sheet title; ``None`` title means no tab."""
    if sheet_title is None:
        return None
    link = _shared_sheet_link(settings.spreadsheet_id, settings.sheet_gid_map, sheet_title)
    if link is None:
        logger.debug("No Discord sheet link available for sheet title %s.", sheet_title)
    return link


def _configure_discord_log_file(settings: RuntimeSettings) -> None:
    """Configure file logging for the Discord bot."""
    log_path = Path(settings.discord_log_file) if settings.discord_log_file else repo_file("logs", "discord_bot.log")
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(log_path, mode="a")
        handler.setLevel(logging.DEBUG)
        formatter = logging.Formatter("%(asctime)s %(name)s %(levelname)5s %(message)s", "%Y-%m-%d %H:%M:%S")
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.propagate = False
        logger.info("Discord bot file logging initialized at %s", log_path)
    except Exception:
        logger.exception("Failed to initialize Discord bot file logging.")


def _sport_choices() -> dict[str, SportType]:
    """Return a mapping of lowercased sport names to Sport subclasses."""
    return {name.lower(): sport_cls for name, sport_cls in get_sport_choices().items()}


def _allowed_sports_label(choices: dict[str, SportType]) -> str:
    """Return a human-friendly, sorted list of sport names."""
    names: list[str] = [sport_cls.name for sport_cls in choices.values()]
    return ", ".join(sorted(names))


def _db_path() -> str:
    return str(state.contests_db_path())


def _vip_presence_for_contest(dk_id: int) -> str | None:
    """Return the cached VIP-presence verdict for ``dk_id``, or ``None``.

    Reads the verdict already cached by the completion-tracking pipeline in
    the `contest_vip_presence` table — no live DraftKings call. Only a
    confirmed `present`/`absent` verdict is returned; `unknown`,
    `unknown_capped`, and "never checked" all map to `None` so the caller
    omits the VIP bullet rather than showing a non-answer.
    """
    conn = sqlite3.connect(_db_path())
    try:
        cached = NotificationStore(conn).get_presence(dk_id)
    finally:
        conn.close()
    if cached is None:
        return None
    status, _checked_at = cached
    return status if status in (VIP_PRESENT, VIP_ABSENT) else None


def _cash_snapshot(contest_db: ContestDatabase, dk_id: int) -> StandingsCashSnapshot:
    """One contest's cash line and VIP rows, empty when none are stored."""
    snapshot = contest_db.get_standings_cash_snapshot(dk_id)
    return snapshot if snapshot is not None else StandingsCashSnapshot((None, None), [])


def _fetch_live_contest(sport_cls: SportType, now: datetime.datetime) -> tuple[tuple, StandingsCashSnapshot] | None:
    """Fetch a live contest matching a sport's criteria, plus its cash line and VIP rows."""
    contest_db = ContestDatabase(_db_path(), logger=logger)
    try:
        contest = contest_db.get_live_contest(sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=now)
        return (contest, _cash_snapshot(contest_db, contest[0])) if contest else None
    finally:
        contest_db.close()


def _format_uptime(seconds: float) -> str:
    """Format a duration in seconds into a compact human string."""
    minutes, sec = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    parts.append(f"{sec}s")
    return " ".join(parts)


def _eastern_start(start_date: object) -> datetime.datetime | None:
    """A stored start in Eastern time, or ``None`` if it is unreadable.

    A stored start is naive system-local time, which ``astimezone`` assumes.
    """
    try:
        return datetime.datetime.fromisoformat(str(start_date)).astimezone(_EASTERN)
    except ValueError:
        logger.warning("Unreadable contest start date: %r", start_date)
        return None


async def _send_cards(ctx: commands.Context, cards: list[Card]) -> None:
    """Send each card as an embed in its own message; two full cards would pass Discord's per-message limit."""
    for card in cards:
        await ctx.send(embed=discord.Embed(title=card.title, description=card.text, colour=card.colour))


def _system_uptime_seconds() -> float | None:
    """Return system uptime in seconds if /proc/uptime is available."""
    try:
        with open("/proc/uptime") as f:
            first_field = f.read().split()[0]
            return float(first_field)
    except (OSError, IndexError, ValueError):
        return None


async def limit_to_channel(settings: RuntimeSettings, ctx: commands.Context) -> bool:
    """Restrict commands to a single configured channel when set."""
    if settings.discord_channel_id is None:
        return True
    channel = getattr(ctx, "channel", None)
    return bool(channel and channel.id == settings.discord_channel_id)


async def on_ready(user: object) -> None:
    """Log the bot connection event."""
    logger.info("Discord bot logged in as %s", user)


async def on_command_error(ctx: commands.Context, error: Exception) -> None:
    """Handle command errors and send a generic failure message."""
    if isinstance(error, commands.CheckFailure):
        # Silently ignore commands from other channels.
        return
    if isinstance(error, commands.CommandNotFound):
        # Ignore unknown commands so the bot only responds to expected prefixes.
        return
    # discord.ext.commands wraps callback exceptions in CommandInvokeError; log
    # the original exception and its traceback instead of just the wrapper repr.
    cause = getattr(error, "original", error)
    logger.error(
        "Command error: %s",
        cause,
        exc_info=(type(cause), cause, getattr(cause, "__traceback__", None)),
    )
    await ctx.send("Something went wrong running that command.")


async def sankayadead(ctx: commands.Context) -> None:
    """Simple liveness response."""
    await ctx.send("ya man")


async def contests(settings: RuntimeSettings, ctx: commands.Context, sport: str | None = None) -> None:
    """Show one live contest for the requested sport."""
    choices = _sport_choices()
    if not sport:
        await ctx.send(f"Pick a sport: {_allowed_sports_label(choices)}")
        return

    sport_key = sport.strip().lower()
    if sport_key not in choices:
        await ctx.send(f"Unknown sport '{sport}'. Allowed options: {_allowed_sports_label(choices)}")
        return

    sport_choice = choices[sport_key]
    if not isinstance(getattr(sport_choice, "name", None), str):
        await ctx.send("Invalid sport configuration.")
        return

    found = _fetch_live_contest(sport_choice, clock.now(datetime.UTC))
    if not found:
        await ctx.send(f"No live contest found for {sport_choice.name}.")
        return

    (dk_id, name, _, positions_paid, start_date), snapshot = found
    contest = _live_contest(settings, dk_id, name, start_date, sport_choice.name, snapshot, positions_paid)
    await _send_cards(ctx, build_live_cards([contest], settings.dashboard_base_url))


def _fetch_live_contests_with_cash_status(
    contest_db: ContestDatabase, sports: list[SportType], now: datetime.datetime
) -> tuple[list[tuple], dict[int, StandingsCashSnapshot]]:
    """Each sport's live pick, by sport name, plus each one's cash line and VIP rows as one snapshot."""
    rows: list[tuple] = []
    for sport_cls in sorted(sports, key=lambda choice: choice.name):
        row = contest_db.get_live_contest(sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=now)
        if row:
            rows.append((*row, sport_cls.name))
    return rows, {dk_id: _cash_snapshot(contest_db, dk_id) for dk_id, *_rest in rows}


def _live_contest(
    settings: RuntimeSettings,
    dk_id: int,
    name: str,
    start_date: str,
    sport: str,
    snapshot: StandingsCashSnapshot,
    positions_paid: int | None,
) -> LiveContest:
    """One live contest's facts, with the cached VIP presence looked up only when no VIP has a score."""
    presence = None if snapshot.vip_statuses else _vip_presence_for_contest(dk_id)
    return LiveContest(
        sport_name=sport,
        contest_name=name,
        dk_id=dk_id,
        start=_eastern_start(start_date),
        snapshot=snapshot,
        places_paid=positions_paid,
        vip_entered=None if presence is None else presence == VIP_PRESENT,
        sheet_link_url=_sheet_link(settings, get_sheet_name(sport)),
    )


async def live(settings: RuntimeSettings, ctx: commands.Context) -> None:
    """Show all live contests across supported sports."""
    now = clock.now(datetime.UTC)
    contest_db = ContestDatabase(_db_path(), logger=logger)
    try:
        rows, snapshots = _fetch_live_contests_with_cash_status(contest_db, list(_sport_choices().values()), now)
    finally:
        contest_db.close()

    if not rows:
        await ctx.send("No live contests found.")
        return

    contests = [
        _live_contest(settings, dk_id, name, start_date, sport, snapshots[dk_id], positions_paid)
        for dk_id, name, _, positions_paid, start_date, sport in rows
    ]
    await _send_cards(ctx, build_live_cards(contests, settings.dashboard_base_url))


class _ReplyScans:
    """Saved scans for a reply: one that cannot be read counts as none, so the reply still goes out.

    The pick reads the scans too, so after ``unreadable`` is set the followed contest, which the
    alerts were last about, stands in for it.
    """

    def __init__(self, store: NotificationStore) -> None:
        self._store = store
        self.unreadable = False

    def get_vip_scan(self, dk_id: int) -> VipScan | None:
        try:
            return self._store.get_vip_scan(dk_id)
        except sqlite3.Error:
            logger.warning("vip_scan read failed dk_id=%s", dk_id, exc_info=True)
            self.unreadable = True
            return None


def _upcoming_pick(
    contest_db: ContestDatabase, scans: _ReplyScans, sport_cls: SportType, now: datetime.datetime
) -> tuple[tuple | None, bool]:
    """The pick's row, and whether it is the followed contest standing in for scans that could not be read."""
    row = pick_upcoming_contest(contest_db, scans, sport_cls, now)
    if scans.unreadable and (followed := contest_db.get_followed_upcoming_contest(sport_cls.name, now=now)):
        return followed, True
    return row, False


def _qualifies(
    contest_db: ContestDatabase, sport_cls: SportType, dk_id: int, followed: bool, names: tuple[str, ...]
) -> bool:
    """Whether the card lists the contest with the qualifying ones: a VIP, or the sport's criteria."""
    fee, keyword = sport_cls.sheet_min_entry_fee, sport_cls.keyword
    return followed or bool(names) or contest_db.meets_criteria(dk_id, fee, keyword)


def _upcoming_contests(
    contest_db: ContestDatabase, store: NotificationStore, sport_cls: SportType, now: datetime.datetime
) -> list[UpcomingContest]:
    """The sport's upcoming pick, the one the alerts follow, then today's other slates."""
    scans = _ReplyScans(store)
    row, followed = _upcoming_pick(contest_db, scans, sport_cls, now)
    if not row:
        return []
    rows = [(row, followed)]
    rows += [(other, False) for other in pick_other_draft_groups(contest_db, scans, sport_cls, now, row)]
    listed = [_upcoming_contest(contest_db, scans, sport_cls, *item) for item in rows]
    return [contest for contest in listed if contest]


def _upcoming_contest(
    contest_db: ContestDatabase, scans: _ReplyScans, sport_cls: SportType, row: tuple, followed: bool
) -> UpcomingContest | None:
    """One listed contest with its saved VIPs, or ``None`` if its start is unreadable."""
    dk_id, name, _, _, start_date = row
    start = _eastern_start(start_date)
    if not start:
        return None
    names, as_of, complete = _saved_vips(scans.get_vip_scan(dk_id))
    qualifies = _qualifies(contest_db, sport_cls, dk_id, followed, names)
    return UpcomingContest(sport_cls.name, name, dk_id, start, qualifies, names, as_of, complete)


def _saved_vips(scan: VipScan | None) -> tuple[tuple[str, ...], datetime.datetime | None, bool]:
    """A scan's names, when they were read (Eastern), and whether they are all of them."""
    if not scan or not scan.scanned_at:
        return (), None, True
    return scan.names, scan.scanned_at.astimezone(_EASTERN), scan.complete


async def upcoming(ctx: commands.Context) -> None:
    """Show each sport's upcoming contests and the VIPs saved for them; reads only the contest DB."""
    now = clock.now(datetime.UTC)
    contest_db = ContestDatabase(_db_path(), logger=logger)
    try:
        store = NotificationStore(contest_db.conn)
        contests = [
            contest
            for sport_cls in _sport_choices().values()
            for contest in _upcoming_contests(contest_db, store, sport_cls, now)
        ]
    finally:
        contest_db.close()

    if not contests:
        await ctx.send("No upcoming contests.")
        return
    await _send_cards(ctx, build_upcoming_cards(contests, now.astimezone(_EASTERN).date()))


async def health(ctx: commands.Context) -> None:
    """Report bot uptime and host uptime if available."""
    uptime = _format_uptime(time.monotonic() - START_TIME)
    sys_uptime_sec = _system_uptime_seconds()
    sys_uptime = _format_uptime(sys_uptime_sec) if sys_uptime_sec is not None else "n/a"
    await ctx.send(f"alive. bot uptime: {uptime}. host uptime: {sys_uptime}")


async def help_command(ctx: commands.Context) -> None:
    """Show a list of available bot commands."""
    choices = _sport_choices()
    allowed = _allowed_sports_label(choices)
    lines = [
        "!sankayadead -> responds 'ya man'",
        "!health -> shows bot uptime",
        (f"!contests <sport> -> shows one live contest for that sport. Sports: {allowed}"),
        "!live -> shows all live contests across supported sports",
        "!upcoming -> shows each sport's next contest, and today's other games",
        "!sports -> lists supported sports",
    ]
    await ctx.send("\n".join(lines))


async def sports(ctx: commands.Context) -> None:
    """List supported sports."""
    choices = _sport_choices()
    allowed = _allowed_sports_label(choices)
    await ctx.send(f"Supported sports: {allowed}")


def create_bot(settings: RuntimeSettings) -> commands.Bot:
    """Construct a Discord application after Runtime bootstrap."""
    intents = discord.Intents.default()
    intents.message_content = True
    application = commands.Bot(
        command_prefix=COMMAND_PREFIX,
        intents=intents,
        help_command=None,
        allowed_mentions=discord.AllowedMentions.none(),
    )

    async def handle_ready() -> None:
        await on_ready(application.user)

    # discord.py inspects registered callbacks' signatures, so the settings are
    # closed over rather than added as a command parameter.
    async def handle_limit_to_channel(ctx: commands.Context) -> bool:
        return await limit_to_channel(settings, ctx)

    async def handle_contests(ctx: commands.Context, sport: str | None = None) -> None:
        await contests(settings, ctx, sport)

    async def handle_live(ctx: commands.Context) -> None:
        await live(settings, ctx)

    application.add_check(handle_limit_to_channel)
    application.event(handle_ready)
    application.event(on_command_error)
    application.command(name="sankayadead")(sankayadead)
    application.command(name="contests")(handle_contests)
    application.command(name="live")(handle_live)
    application.command(name="upcoming")(upcoming)
    application.command(name="health")(health)
    application.command(name="help")(help_command)
    application.command(name="sports")(sports)
    return application


def main() -> None:
    """Start the Discord bot process."""
    settings = load_runtime_settings()
    configure_logging()
    _configure_discord_log_file(settings)
    if not settings.bot_token:
        raise RuntimeError("DISCORD_BOT_TOKEN is not set. Set it before starting the Discord bot.")
    create_bot(settings).run(settings.bot_token)


if __name__ == "__main__":
    main()
