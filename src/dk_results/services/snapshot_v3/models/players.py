"""Contract for a sport payload's `players` rows. Loosely typed for now; a later change models it field by field."""

from __future__ import annotations

from typing import Literal

from pydantic import Field, StrictInt, StrictStr, model_validator

from dk_results.services.snapshot_v3.models.base import ContractModel, LooseSection, omittable
from dk_results.services.snapshot_v3.models.names import PADDED_NAME_MESSAGE, is_padded
from dk_results.services.snapshot_v3.models.numbers import FiniteFloat, Percentage
from dk_results.services.snapshot_v3.models.rules import broken_rule, is_blank


class LiveGolf(ContractModel):
    """DataGolf's Live golf for one golfer: the in-tournament leaderboard state and chances of a Golfer match."""

    as_of: StrictStr = Field(description="DataGolf's update time, ISO 8601 UTC.")
    matched_by: Literal["exact", "correction", "fuzzy"] = Field(description="How the Golfer match was made.")
    dg_id: StrictInt = omittable("DataGolf's golfer id, present whenever DataGolf sends it.")
    dg_name: StrictStr = omittable("DataGolf's name as sent; present exactly when matched_by is not exact.")
    position: StrictStr = omittable('Leaderboard position as sent: "3", "T63", "WD".')
    score_to_par: FiniteFloat = omittable("Total score to par.")
    today: FiniteFloat = omittable("Today's score to par.")
    thru: StrictStr = omittable('Holes completed today as sent: "F", "9".')
    tee_time: StrictStr = omittable("Tee time as sent, for a golfer who has not started; never with thru.")
    make_cut_pct: Percentage = omittable("Chance of making the cut; only while a cut is in play.")
    win_pct: Percentage = omittable("Chance of winning.")
    top5_pct: Percentage = omittable("Chance of a top-5 finish.")
    top10_pct: Percentage = omittable("Chance of a top-10 finish.")
    top20_pct: Percentage = omittable("Chance of a top-20 finish.")


class SportPlayer(LooseSection):
    """One row of a sport payload's `players`.

    Not typed field by field yet, except `captain_ownership_pct`, `live_golf` and the Scorecard fields below,
    each omitted when its source does not supply it. A `name` it carries has no leading or trailing whitespace.
    """

    captain_ownership_pct: Percentage = omittable(
        "Share of entries that used the player as Captain, in percentage points; `ownership_pct` includes it. "
        "0 when nobody did. Omitted when the contest has no Captain slot or the standings carry no ownership yet."
    )

    live_golf: LiveGolf = omittable("Present on a golf row whose golfer matches a DataGolf golfer.")

    rt_projection: FiniteFloat = omittable()
    stats_text: StrictStr = omittable()
    time_remaining_minutes: FiniteFloat = omittable()
    value_icon: Literal["fire", "ice"] = omittable()

    @model_validator(mode="after")
    def _name_and_key_say_something(self) -> SportPlayer:
        """Either may be absent or null; one that is given is non-blank text."""
        for field in ("name", "player_key"):
            value = (self.model_extra or {}).get(field)
            if value is not None and (not isinstance(value, str) or is_blank(value)):
                raise broken_rule(field, "must be non-blank text")
        return self

    @model_validator(mode="after")
    def _name_is_trimmed(self) -> SportPlayer:
        name = (self.model_extra or {}).get("name")
        if isinstance(name, str) and is_padded(name):
            raise ValueError(f"name {PADDED_NAME_MESSAGE}")
        return self
