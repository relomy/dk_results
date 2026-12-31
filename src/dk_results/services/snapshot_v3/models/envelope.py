"""Contract for the snapshot envelope: root model, contract check, JSON Schema."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import Field, StrictInt, StrictStr, StringConstraints, ValidationError

from dk_results.services.snapshot_v3.constants import PRODUCER_COMMIT_PATTERN
from dk_results.services.snapshot_v3.models.base import ContractModel, LooseSection, omittable
from dk_results.services.snapshot_v3.models.contest import Contest
from dk_results.services.snapshot_v3.models.numbers import FiniteFloat, NonEmptyStr, NonNegativeFloat, Percentage
from dk_results.services.snapshot_v3.models.players import SportPlayer
from dk_results.services.snapshot_v3.models.upcoming import UpcomingContest


class SelectionReason(LooseSection):
    """Why the primary contest was selected."""


class PrimaryContest(ContractModel):
    """The contest the sport payload is built around."""

    contest_id: StrictStr
    contest_key: StrictStr
    selection_reason: SelectionReason
    selected_at: StrictStr


class CutScore(ContractModel):
    """DataGolf's probability that the cut falls at one score to par."""

    score_to_par: FiniteFloat
    pct: Percentage


class LiveCut(ContractModel):
    """A golf tournament's Cut distribution."""

    distribution: list[CutScore] = Field(min_length=1, description="Sorted by score_to_par, ascending.")
    as_of: StrictStr = Field(description="DataGolf's update time, ISO 8601 UTC.")


class Game(ContractModel):
    """One DraftKings Competition in the sport's draft group."""

    competition_id: StrictInt = Field(description="DraftKings' competition ID; the stable key.")
    away: NonEmptyStr = Field(description="The away team's abbreviation as DraftKings gives it.")
    home: NonEmptyStr = Field(description="The home team's abbreviation as DraftKings gives it.")
    state: Literal["upcoming", "live", "final", "unknown"] = Field(
        description="`upcoming`, `live`, `final` (DraftKings `CompetitionOver` or `ScoresOfficial`, so scores may "
        "still be unofficial), or `unknown` for any other value."
    )
    start_time: StrictStr = Field(description="Scheduled start, ISO 8601 UTC.")
    time_remaining_minutes: NonNegativeFloat = omittable(
        "NBA and NFL games while `live`: game minutes left, or in overtime the minutes left in that period. "
        "Omitted when DraftKings' clock is missing or out of range."
    )


class SportPayload(ContractModel):
    """One sport's slice of the snapshot."""

    draftkings_sport: NonEmptyStr = Field(
        description="The DraftKings sport of this variant, e.g. `GOLF` for `pgashowdown`, `NFL` for `nflshowdown`."
    )
    status: Literal["ok", "stale", "error"]
    updated_at: StrictStr
    players: list[SportPlayer]
    primary_contest: PrimaryContest
    contests: list[Contest]
    live_cut: LiveCut = omittable("Present on a golf sport payload while a cut is in play.")
    games: list[Game] = omittable(
        "The draft group's games, ordered by `start_time` then `competition_id`. "
        "Omitted when the draftables read fails or yields no game."
    )


ProducerCommit = Annotated[StrictStr, StringConstraints(pattern=f"^{PRODUCER_COMMIT_PATTERN}$")]


class PresenceWarning(ContractModel):
    """A presence rule the snapshot broke: the field left blank and the rule that expected it filled."""

    path: StrictStr
    rule: StrictStr


class SnapshotEnvelope(ContractModel):
    """A schema-3 live snapshot, keyed by lowercase sport name."""

    schema_version: Literal[3]
    snapshot_at: StrictStr
    generated_at: StrictStr
    producer_commit: ProducerCommit | None
    sports: dict[str, SportPayload] = Field(description="Empty only when `upcoming_contests` is present.")
    upcoming_contests: dict[str, UpcomingContest] = omittable(
        "Each sport's contest that has no live data yet, keyed as `sports` is; a sport may be in either or both. "
        "Omitted when there is none."
    )
    presence_warnings: list[PresenceWarning]


def _format_location(location: Sequence[int | str]) -> str:
    path = ""
    for part in location:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path.lstrip(".")


def contract_violations(envelope: Any) -> list[str]:
    """Check an envelope against the contract; one ``"<path>: <reason>"`` per violation."""
    try:
        SnapshotEnvelope.model_validate(envelope)
    except ValidationError as exc:
        return [f"{_format_location(error['loc'])}: {error['msg']}" for error in exc.errors()]
    return []


def snapshot_json_schema() -> dict[str, Any]:
    """The contract as a JSON Schema document."""
    schema = SnapshotEnvelope.model_json_schema()
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
