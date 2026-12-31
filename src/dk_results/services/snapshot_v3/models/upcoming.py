"""Contract for one sport's entry in `upcoming_contests`."""

from __future__ import annotations

from pydantic import Field, StrictBool, StrictStr

from dk_results.services.snapshot_v3.models.base import ContractModel, omittable
from dk_results.services.snapshot_v3.models.numbers import NonEmptyStr


class UpcomingContest(ContractModel):
    """A sport's contest before its live data: still to start, or just started and not yet in `sports`."""

    contest_id: NonEmptyStr
    contest_key: NonEmptyStr = Field(description="As `contests[].contest_key` will be once the contest is live.")
    name: StrictStr
    draftkings_sport: NonEmptyStr = Field(description="As `sports.*.draftkings_sport`.")
    start_time: NonEmptyStr = Field(description="Scheduled start, ISO 8601 UTC. It is in the past once started.")
    draftkings_url: NonEmptyStr = Field(description="The contest's page on DraftKings.")
    vips: list[NonEmptyStr] = Field(description="VIPs seen entered at the last read. Empty if none or not read.")
    vips_complete: StrictBool = Field(description="False when `vips` may be only some of the VIPs entered.")
    vips_checked_at: StrictStr = omittable(
        "ISO 8601 UTC time the entrant list was last read. Omitted when it has not been read."
    )
