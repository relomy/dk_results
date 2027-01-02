"""Contract for the snapshot envelope: root model, contract check, JSON Schema."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import Field, StrictInt, StrictStr, StringConstraints, ValidationError, field_validator, model_validator
from pydantic_core import ErrorDetails, PydanticCustomError

from dk_results.services.snapshot_v3.constants import PRODUCER_COMMIT_PATTERN
from dk_results.services.snapshot_v3.models.base import ContractModel, LooseSection, omittable
from dk_results.services.snapshot_v3.models.contest import Contest
from dk_results.services.snapshot_v3.models.numbers import FiniteFloat, NonEmptyStr, NonNegativeFloat, Percentage
from dk_results.services.snapshot_v3.models.players import SportPlayer
from dk_results.services.snapshot_v3.models.rules import IsoTimestampStr, NonBlankNonEmptyStr, broken_rule, is_blank
from dk_results.services.snapshot_v3.models.upcoming import UpcomingContest


class SelectionReason(LooseSection):
    """Why the primary contest was selected."""


class PrimaryContest(ContractModel):
    """The contest the sport payload is built around."""

    contest_id: StrictStr
    contest_key: StrictStr
    selection_reason: SelectionReason
    selected_at: IsoTimestampStr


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

    draftkings_sport: NonBlankNonEmptyStr = Field(
        description="The DraftKings sport of this variant, e.g. `GOLF` for `pgashowdown`, `NFL` for `nflshowdown`."
    )
    status: Literal["ok", "stale", "error"]
    updated_at: IsoTimestampStr
    players: list[SportPlayer]
    primary_contest: PrimaryContest
    contests: list[Contest]
    live_cut: LiveCut = omittable("Present on a golf sport payload while a cut is in play.")
    games: list[Game] = omittable(
        "The draft group's games, ordered by `start_time` then `competition_id`. "
        "Omitted when the draftables read fails or yields no game."
    )

    @field_validator("contests")
    @classmethod
    def _one_contest(cls, contests: list[Contest]) -> list[Contest]:
        if len(contests) != 1:
            raise PydanticCustomError("one_contest", "must contain exactly 1 contest")
        return contests

    @model_validator(mode="after")
    def _primary_contest_is_the_contest(self) -> SportPayload:
        for field in ("contest_id", "contest_key"):
            if getattr(self.primary_contest, field) != getattr(self.contests[0], field):
                raise broken_rule(f"primary_contest.{field}", f"must match contests[0].{field}")
        return self

    @model_validator(mode="after")
    def _swing_players_are_in_the_contest(self) -> SportPayload:
        """Skipped when neither the players nor a VIP lineup carries a player key."""
        metrics = self.contests[0].metrics
        threat = metrics.threat if metrics else None
        swing_players = (threat.top_swing_players if threat else None) or []
        known = self._player_keys()
        for index, swing in enumerate(swing_players):
            if known and not is_blank(swing.player_key) and swing.player_key not in known:
                raise broken_rule(
                    f"contests[0].metrics.threat.top_swing_players[{index}].player_key",
                    "is not in known contest player set",
                )
        return self

    def _player_keys(self) -> set[str]:
        """Every player key in `players` and the VIP lineups; a locked slot can carry none."""
        keys = [(player.model_extra or {}).get("player_key") for player in self.players]
        keys += [slot.player_key for row in self.contests[0].vip_lineups for slot in row.players_live or []]
        return {key for key in keys if key and not is_blank(key)}


ProducerCommit = Annotated[StrictStr, StringConstraints(pattern=f"^{PRODUCER_COMMIT_PATTERN}$")]


class PresenceWarning(ContractModel):
    """A presence rule the snapshot broke: the field left blank and the rule that expected it filled."""

    path: StrictStr
    rule: StrictStr


class SnapshotEnvelope(ContractModel):
    """A schema-3 live snapshot, keyed by lowercase sport name."""

    schema_version: Literal[3]
    snapshot_at: IsoTimestampStr
    generated_at: IsoTimestampStr
    producer_commit: ProducerCommit | None
    sports: dict[str, SportPayload] = Field(description="Empty only when `upcoming_contests` is present.")
    upcoming_contests: dict[str, UpcomingContest] = omittable(
        "Each sport's contest that has no live data yet, keyed as `sports` is; a sport may be in either or both. "
        "Omitted when there is none."
    )
    presence_warnings: list[PresenceWarning]

    @field_validator("sports")
    @classmethod
    def _contests_sit_under_their_sport(cls, sports: dict[str, SportPayload]) -> dict[str, SportPayload]:
        for sport, payload in sports.items():
            contest = payload.contests[0]
            if contest.sport != sport.lower():
                raise broken_rule(f"{sport}.contests[0].sport", "must match sport key")
            if contest.contest_key != f"{sport.lower()}:{contest.contest_id}":
                raise broken_rule(f"{sport}.contests[0].contest_key", "must match sport and contest_id")
        return sports

    @model_validator(mode="after")
    def _has_something_to_show(self) -> SnapshotEnvelope:
        if not self.sports and not self.upcoming_contests:
            raise broken_rule("sports", "must contain at least one sport payload when there is no upcoming contest")
        return self


def _format_location(location: Sequence[int | str]) -> str:
    path = ""
    for part in location:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    return path.lstrip(".")


def _error_path(error: ErrorDetails) -> str:
    field = error.get("ctx", {}).get("field")
    return _format_location((*error["loc"], field) if field else error["loc"])


def contract_violations(envelope: Any) -> list[str]:
    """Check an envelope against the contract; one ``"<path>: <reason>"`` per violation.

    A rule that links several fields runs only once those fields are valid, so one run may not report every fault.
    """
    try:
        SnapshotEnvelope.model_validate(envelope)
    except ValidationError as exc:
        return [f"{_error_path(error)}: {error['msg']}" for error in exc.errors()]
    return []


def snapshot_json_schema() -> dict[str, Any]:
    """The contract as a JSON Schema document."""
    schema = SnapshotEnvelope.model_json_schema()
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **schema}
