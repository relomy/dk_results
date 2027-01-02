"""The Tuesday to Monday week a recap covers, in Eastern days."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from zoneinfo import ZoneInfo

_EASTERN = ZoneInfo("America/New_York")
_MONDAY = 0


@dataclass(frozen=True)
class RecapWeek:
    """The seven days ending on the Monday ``ending``."""

    ending: datetime.date

    def __post_init__(self) -> None:
        if self.ending.weekday() != _MONDAY:
            raise ValueError(f"a recap week ends on a Monday, not {self.ending.isoformat()}")

    @property
    def starting(self) -> datetime.date:
        return self.ending - datetime.timedelta(days=6)

    @classmethod
    def before(cls, now: datetime.datetime) -> RecapWeek:
        """The week ending on the last Monday before ``now``'s (tz-aware) Eastern day; on a Monday, a week ago."""
        today = now.astimezone(_EASTERN).date()
        return cls(today - datetime.timedelta(days=today.weekday() or 7))

    def over_by(self, now: datetime.datetime) -> bool:
        return self.ending < now.astimezone(_EASTERN).date()
