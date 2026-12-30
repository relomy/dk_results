"""The text of everything sent to Discord: pushed announcements and the bot's reply cards (ADR-0010).

Callers import from this package. A change belongs in:

- `announcements`: the seven pushed kinds, their input dataclasses, and ``DISCORD_ROLE_MAP``.
- `reply_cards`: the `!upcoming`, `!live` and `!contests` cards and their input dataclasses.
- `chrome`: what both use (``SPORT_EMOJI``, name escaping, links, time text). It imports neither.

Named ``discord_announcements`` rather than ``discord``: the repo's
test harness (``tests/conftest.py``) puts ``src/dk_results`` on ``sys.path``,
and a same-named ``discord`` package there would shadow the real, pip-installed
``discord.py`` library that ``bot/discord_bot.py`` imports.
"""

from dk_results.discord_announcements.announcements import CONTEST_ENDED_PREFIX as CONTEST_ENDED_PREFIX
from dk_results.discord_announcements.announcements import DISCORD_ROLE_MAP as DISCORD_ROLE_MAP
from dk_results.discord_announcements.announcements import CashedVip as CashedVip
from dk_results.discord_announcements.announcements import MissedVip as MissedVip
from dk_results.discord_announcements.announcements import SoftFinishSummary as SoftFinishSummary
from dk_results.discord_announcements.announcements import (
    build_bonus_achievement_announcement as build_bonus_achievement_announcement,
)
from dk_results.discord_announcements.announcements import (
    build_double_up_found_announcement as build_double_up_found_announcement,
)
from dk_results.discord_announcements.announcements import build_milestone_announcement as build_milestone_announcement
from dk_results.discord_announcements.announcements import (
    build_replay_gif_announcement as build_replay_gif_announcement,
)
from dk_results.discord_announcements.announcements import (
    build_soft_finish_announcement as build_soft_finish_announcement,
)
from dk_results.discord_announcements.announcements import mark_ended as mark_ended
from dk_results.discord_announcements.chrome import DEFAULT_DASHBOARD_BASE_URL as DEFAULT_DASHBOARD_BASE_URL
from dk_results.discord_announcements.chrome import DEFAULT_SPORT_EMOJI as DEFAULT_SPORT_EMOJI
from dk_results.discord_announcements.chrome import SPORT_EMOJI as SPORT_EMOJI
from dk_results.discord_announcements.chrome import dashboard_link as dashboard_link
from dk_results.discord_announcements.chrome import escape_name as escape_name
from dk_results.discord_announcements.chrome import relative_time_from_seconds as relative_time_from_seconds
from dk_results.discord_announcements.chrome import sheet_link as sheet_link
from dk_results.discord_announcements.chrome import sport_emoji as sport_emoji
from dk_results.discord_announcements.reply_cards import LIVE_COLOUR as LIVE_COLOUR
from dk_results.discord_announcements.reply_cards import UPCOMING_COLOUR as UPCOMING_COLOUR
from dk_results.discord_announcements.reply_cards import Card as Card
from dk_results.discord_announcements.reply_cards import LiveContest as LiveContest
from dk_results.discord_announcements.reply_cards import UpcomingContest as UpcomingContest
from dk_results.discord_announcements.reply_cards import build_live_cards as build_live_cards
from dk_results.discord_announcements.reply_cards import build_upcoming_cards as build_upcoming_cards
