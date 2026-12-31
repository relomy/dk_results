"""The completion workflow's ports, config and clock, shared by its modules."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from dk_results import discord_announcements
from dk_results.sport_processor import BonusSenderPort

if TYPE_CHECKING:
    from dk_results.domain.sport import Sport


class PresenceOracle(Protocol):
    """The presence-verdict provider the processor consults for suppression."""

    def verdict(self, dk_id: int, start_date: str, vip_names: list[str]) -> str: ...


class MilestoneSenderPort(BonusSenderPort, Protocol):
    """A sender whose messages can be edited or deleted later (the bot-token client; a webhook sender is not one)."""

    def post_message(self, message: str) -> str | None:
        """Send, returning the new message's id; ``None`` when it was split or Discord named none."""
        ...

    def edit_message(self, message_id: str, message: str) -> None:
        """Replace a sent message's text without pinging anyone; raises when it did not take effect."""
        ...

    def delete_message(self, message_id: str) -> None:
        """Delete a sent message; one already gone is not an error."""
        ...


@dataclass(frozen=True)
class CompletionProcessorConfig:
    """Presentation and scheduling inputs resolved by the composition root."""

    sport_choices: Mapping[str, type[Sport]]
    warning_schedules: Mapping[str, list[int]]
    default_warning_schedule: list[int]
    sport_emoji: Mapping[str, str]
    spreadsheet_id: str | None
    sheet_gid_map: Mapping[str, int]
    vips: list[str]
    dashboard_base_url: str | None = discord_announcements.DEFAULT_DASHBOARD_BASE_URL
    # Whether milestone announcements may be sent this run. Resolved explicitly
    # at the composition root (from ``DISCORD_NOTIFICATIONS_ENABLED``) and
    # independent of whether a sender is wired: "off" is a deliberate state, so a
    # disabled run still constructs the processor and short-circuits every send.
    notifications_enabled: bool = True
    # Whether the dashboard has a replay of the contest to link from its results message. Asked while the message
    # is written, so it must be quick and must not raise.
    has_replay: Callable[[int], bool] = lambda _dk_id: False
