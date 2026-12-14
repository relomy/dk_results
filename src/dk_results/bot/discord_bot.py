import datetime
import logging
import sqlite3
import time
from pathlib import Path

import discord
from dfs_common import state
from discord.ext import commands

from dk_results import clock
from dk_results.config import RuntimeSettings, load_runtime_settings
from dk_results.discord_announcements import NO_LINKS_PART as _NO_LINKS_PART
from dk_results.discord_announcements import build_milestone_announcement as _shared_build_milestone_announcement
from dk_results.discord_announcements import dk_and_links_parts as _shared_dk_and_links_parts
from dk_results.discord_announcements import relative_time_from_seconds as _shared_relative_time
from dk_results.discord_announcements import sheet_link as _shared_sheet_link
from dk_results.discord_announcements import sport_emoji as _shared_sport_emoji
from dk_results.domain.sport import Sport, get_sheet_name, get_sport_choices
from dk_results.logging import configure_logging
from dk_results.notifications.vip_presence import VIP_ABSENT, VIP_PRESENT
from dk_results.paths import repo_file
from dk_results.persistence.contestdatabase import ContestDatabase, StandingsCashSnapshot
from dk_results.persistence.notification_store import NotificationStore

logger = logging.getLogger(__name__)

COMMAND_PREFIX = "!"
START_TIME = time.monotonic()


SportType = type[Sport]


def _sheet_link(settings: RuntimeSettings, sheet_title: str | None) -> str | None:
    """Return a Discord-safe Google Sheets link for a sheet title; ``None`` title means no tab."""
    if sheet_title is None:
        logger.debug("Sport has no Sheet tab; no Discord sheet link.")
        return None
    link = _shared_sheet_link(settings.spreadsheet_id, settings.sheet_gid_map, sheet_title)
    if link is None:
        logger.debug("No Discord sheet link available for sheet title %s.", sheet_title)
    return link


def _sport_sheet_title(sport_cls: SportType) -> str | None:
    """Resolve the Sheet tab title for a Sport subclass (``None`` = no tab)."""
    return sport_cls.sheet_name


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


def _fetch_live_contest(sport_cls: SportType, now: datetime.datetime) -> tuple | None:
    """Fetch a live contest matching a sport's criteria from the database."""
    contest_db = ContestDatabase(_db_path(), logger=logger)
    try:
        return contest_db.get_live_contest(sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=now)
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


def _format_time_until(start_date: str, now: datetime.datetime) -> str | None:
    """Return a short human string for time remaining until start_date."""
    try:
        start_dt = datetime.datetime.fromisoformat(start_date)
    except (TypeError, ValueError):
        return None
    delta = start_dt - clock.wall(now, start_dt.tzinfo)
    if delta.total_seconds() <= 0:
        return None
    return f"⏳ {_shared_relative_time(int(delta.total_seconds()))}"


def _format_time_since(start_date: str, now: datetime.datetime) -> str | None:
    """Return a short human string for time elapsed since start_date, or None if not yet started."""
    try:
        start_dt = datetime.datetime.fromisoformat(start_date)
    except (TypeError, ValueError):
        return None
    delta = clock.wall(now, start_dt.tzinfo) - start_dt
    if delta.total_seconds() <= 0:
        return None
    return f"started {_shared_relative_time(int(delta.total_seconds()))} ago"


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

    contest = _fetch_live_contest(sport_choice, clock.now(datetime.UTC))
    if not contest:
        await ctx.send(f"No live contest found for {sport_choice.name}.")
        return

    dk_id, name, _, _, start_date = contest
    sheet_link = _sheet_link(settings, _sport_sheet_title(sport_choice))
    message = _shared_build_milestone_announcement(
        prefix="Live",
        sport_name=sport_choice.name,
        contest_name=name,
        start_date=str(start_date),
        dk_id=dk_id,
        sheet_link_url=sheet_link,
        dashboard_base_url=settings.dashboard_base_url,
        vip_presence=_vip_presence_for_contest(dk_id),
    )
    await ctx.send(message)


def _format_vip_cash_bullet(
    status,
    cash_line: tuple[int | None, float | None] | None,
    cash_part: str,
) -> str:
    """Format one VIP's cash-status bullet."""
    cash_line_rank = cash_line[0] if cash_line else None
    cash_line_points = cash_line[1] if cash_line else None
    projected_cashing = cash_line_rank is not None and status.rank is not None and status.rank <= cash_line_rank
    emoji = "🤑" if projected_cashing else "☠️"
    delta_part = ""
    if cash_line_points is not None and status.points is not None:
        delta_part = f" ({status.points - cash_line_points:+.1f} pts)"
    return f"• {emoji} {status.vip_name}: {status.points} pts{delta_part}, rank {status.rank}{cash_part}"


def _format_vip_cash_bullets(
    vip_statuses: list,
    cash_line: tuple[int | None, float | None] | None,
    positions_paid: int | None,
) -> list[str]:
    """Format one bullet per persisted VIP cash-status row, or none if there aren't any."""
    if not vip_statuses:
        return []
    cash_part = f" (cash: top {positions_paid})" if positions_paid is not None else ""
    return [_format_vip_cash_bullet(status, cash_line, cash_part) for status in vip_statuses]


def _fetch_live_contests_with_cash_status(
    contest_db: ContestDatabase, allowed_sports: list[str], now: datetime.datetime
) -> tuple[list[tuple], dict[int, StandingsCashSnapshot]]:
    """Fetch live contest rows plus each one's cash line and VIP rows as one snapshot."""
    rows = contest_db.get_live_contests(sports=allowed_sports, now=now)
    snapshots = {}
    for dk_id, *_rest in rows:
        snapshot = contest_db.get_standings_cash_snapshot(dk_id)
        snapshots[dk_id] = snapshot if snapshot is not None else StandingsCashSnapshot((None, None), [])
    return rows, snapshots


def _format_live_contest_block(
    settings: RuntimeSettings,
    dk_id: int,
    name: str,
    start_date: str,
    sport: str,
    snapshot: StandingsCashSnapshot,
    positions_paid: int | None,
    now: datetime.datetime,
) -> str:
    """Format one contest's `!live` block.

    Deviates from the shared `build_milestone_announcement` chrome
    (bot-side seam, ADR candidate pending): the elapsed-time-since-start is
    shown alongside the start date. When any link (Dashboard or
    Sheet) exists, the links appear on their own bullet after the DraftKings
    link; with neither, ``Sheet: n/a`` is joined onto the DraftKings line.
    Cash bullets are computed first so the VIP-presence bullet can be
    suppressed once they're available (contest-level redundancy: a VIP with a
    cash-status bullet is already known to be present).
    """
    cash_bullets = _format_vip_cash_bullets(snapshot.vip_statuses, snapshot.cash_line, positions_paid)
    sheet_link = _sheet_link(settings, get_sheet_name(sport))
    dk_part, links_part = _shared_dk_and_links_parts(dk_id, sport, sheet_link, settings.dashboard_base_url)
    header = f"Live: {_shared_sport_emoji(sport)} {sport} — {name}"
    elapsed = _format_time_since(str(start_date), now)
    time_line = f"🕒 {start_date} ({elapsed})" if elapsed else f"🕒 {start_date}"
    lines = [header, f"• {time_line}", f"• {dk_part}"]
    if links_part == _NO_LINKS_PART:
        lines[-1] = f"• {dk_part} | {links_part}"
    else:
        lines.append(f"• {links_part}")
    if not cash_bullets:
        presence = _vip_presence_for_contest(dk_id)
        if presence is not None:
            lines.append(f"• ⭐ VIP: {presence}")
    return "\n".join([*lines, *cash_bullets])


async def live(settings: RuntimeSettings, ctx: commands.Context) -> None:
    """Show all live contests across supported sports."""
    choices = _sport_choices()
    allowed_sports: list[str] = [sport_cls.name for sport_cls in choices.values()]

    now = clock.now(datetime.UTC)
    contest_db = ContestDatabase(_db_path(), logger=logger)
    try:
        rows, snapshots = _fetch_live_contests_with_cash_status(contest_db, allowed_sports, now)
    finally:
        contest_db.close()

    if not rows:
        await ctx.send("No live contests found.")
        return

    blocks = [
        _format_live_contest_block(
            settings,
            dk_id,
            name,
            start_date,
            sport,
            snapshots[dk_id],
            positions_paid,
            now,
        )
        for dk_id, name, _, positions_paid, start_date, sport in rows
    ]
    await ctx.send("\n\n".join(blocks))


async def upcoming(ctx: commands.Context) -> None:
    """Show the next upcoming contest per sport."""
    choices = _sport_choices()
    now = clock.now(datetime.UTC)
    contest_db = ContestDatabase(_db_path(), logger=logger)
    try:
        lines = []
        for sport_cls in choices.values():
            upcoming_any = contest_db.get_next_upcoming_contest_any(sport_cls.name, now=now)
            if not upcoming_any:
                continue

            upcoming_match = contest_db.get_next_upcoming_contest(
                sport_cls.name, sport_cls.sheet_min_entry_fee, sport_cls.keyword, now=now
            )
            dk_id, name, _, _, start_date = upcoming_match or upcoming_any
            suffix = "" if upcoming_match else " (failed criteria)"
            relative = _format_time_until(str(start_date), now)
            relative_part = f" ({relative})" if relative else ""
            lines.append(
                f"{sport_cls.name}: name={name}, "
                f"start_date={start_date}{relative_part}{suffix}, "
                f"url=<https://www.draftkings.com/contest/gamecenter/{dk_id}#/>"
            )
    finally:
        contest_db.close()

    if not lines:
        return

    await ctx.send("\n".join(lines))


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
        "!upcoming -> shows next upcoming contest per sport",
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
    application = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents, help_command=None)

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
