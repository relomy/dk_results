"""Contract for ``results/replay/<contest_id>.json`` and ``results/live-replay/<contest_id>.json``, version 1."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, StrictBool, StrictInt, StrictStr, model_validator

from dk_results.services.snapshot_v3.models.base import ContractModel, omittable
from dk_results.services.snapshot_v3.models.numbers import FiniteFloat, NonEmptyStr

MAX_STEPS = 200
MAX_TURNING_POINTS = 7

PlayerStatus = Literal["upcoming", "live", "final"]
SwingKind = Literal["into_cash", "out_of_cash", "gain", "loss"]


class ReplayStep(ContractModel):
    """One stored snapshot of the contest."""

    at: StrictStr = Field(description="The snapshot's snapshot_at, ISO 8601 UTC.")
    cash_points: FiniteFloat | None = Field(description="The cash line in points; null when the snapshot had none.")
    gap_before: StrictBool = Field(
        description="True when more than 12 minutes passed between two stored snapshots just before this step, "
        "judged before thinning."
    )


class ReplayPlayer(ContractModel):
    """A player some VIP rostered. Arrays hold one value per step."""

    name: StrictStr
    position: StrictStr | None
    team: StrictStr | None
    ownership_pct: FiniteFloat | None
    game_start: StrictStr | None
    points: list[FiniteFloat | None] = Field(description="Per step, without the Captain multiplier.")
    status: list[PlayerStatus | None] = Field(description="Per step.")


class ReplaySlot(ContractModel):
    """One roster slot; `player_key` is null while the player is hidden."""

    slot: NonEmptyStr
    player_key: StrictStr | None
    multiplier: FiniteFloat


class ReplayLineup(ContractModel):
    """A VIP's lineup from `from_step` until the next item: a new item only on a reveal or a late swap."""

    from_step: StrictInt = Field(ge=0)
    slots: list[ReplaySlot]


class TurningPointPlayer(ContractModel):
    """The player who best explains a turning point. `player_key` may be missing from `players`."""

    player_key: StrictStr
    name: StrictStr
    gained: FiniteFloat = Field(description="The player's own points, without the Captain multiplier.")
    rostered: StrictBool
    ownership_pct: FiniteFloat | None


class TurningPoint(ContractModel):
    """A step where the VIP's margin over the cash line crossed it or moved sharply."""

    step: StrictInt = Field(ge=0)
    kind: SwingKind
    margin: FiniteFloat = Field(description="VIP points minus the cash line at `step`.")
    player: TurningPointPlayer | None


class ReplayVip(ContractModel):
    """One VIP entry. `points` and `rank` hold one value per step."""

    entry_key: StrictStr
    name: StrictStr
    points: list[FiniteFloat | None]
    rank: list[StrictInt | None]
    lineups: list[ReplayLineup]
    turning_points: list[TurningPoint] = Field(max_length=MAX_TURNING_POINTS)


class Replay(ContractModel):
    """One contest's replay: a finished one, or with ``live`` one still being followed."""

    schema_version: Literal[1]
    live: Literal[True] = omittable("Present only in results/live-replay/, the file written while the contest runs.")
    contest_id: StrictStr
    sport: StrictStr
    contest_name: StrictStr
    start_time: StrictStr
    completed_at: StrictStr | None
    ends_final: StrictBool = Field(description="False when no snapshot of the completed contest exists.")
    paid_places: StrictInt | None
    entry_count: StrictInt | None = Field(
        description="The contest's entries; in a live file its maximum, which the real field can be under."
    )
    steps: list[ReplayStep] = Field(min_length=1, max_length=MAX_STEPS)
    players: dict[str, ReplayPlayer]
    vips: list[ReplayVip]

    @model_validator(mode="after")
    def _per_step_arrays_match_the_steps(self) -> Replay:
        arrays: list[tuple[str, list[Any]]] = []
        for key, player in self.players.items():
            arrays += [(f"players.{key}.points", player.points), (f"players.{key}.status", player.status)]
        for index, vip in enumerate(self.vips):
            arrays += [(f"vips[{index}].points", vip.points), (f"vips[{index}].rank", vip.rank)]
        for path, values in arrays:
            if len(values) != len(self.steps):
                raise ValueError(f"{path} has {len(values)} values for {len(self.steps)} steps")
        return self


class ListedVip(ContractModel):
    """How one VIP entry stood at the replay's last step."""

    entry_key: StrictStr
    name: StrictStr
    margin: FiniteFloat | None = Field(description="VIP points minus the cash line; null when unknown.")
    rank: StrictInt | None


class ListedReplay(ContractModel):
    """One contest that has a replay file."""

    contest_id: StrictStr
    sport: StrictStr
    contest_name: StrictStr
    start_time: StrictStr
    completed_at: StrictStr | None
    ends_final: StrictBool = Field(description="False when the replay stops before the contest ended.")
    paid_places: StrictInt | None
    entry_count: StrictInt | None = Field(description="As in the replay file.")
    live: Literal[True] = omittable("Present when the item is for the live file, not the finished one.")
    expires_at: StrictStr = Field(description="ISO 8601 UTC; the item is removed once this has passed.")
    vips: list[ListedVip] = Field(
        description="In the replay file's order, by final rank; empty when the contest has no VIPs."
    )


class ReplayList(ContractModel):
    """``results/replays.json``: every contest with a replay file, newest first."""

    schema_version: Literal[1]
    replays: list[ListedReplay]


def replay_list_json_schema() -> dict[str, Any]:
    """The replay list contract as a JSON Schema document."""
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **ReplayList.model_json_schema()}


def replay_json_schema() -> dict[str, Any]:
    """The replay contract as a JSON Schema document."""
    return {"$schema": "https://json-schema.org/draft/2020-12/schema", **Replay.model_json_schema()}
