"""Contract for `contest.vip_lineups` rows and their `players_live` slots."""

from __future__ import annotations

from pydantic import StrictBool, StrictInt, StrictStr, model_validator

from dk_results.services.snapshot_v3.models.base import ContractModel, omittable
from dk_results.services.snapshot_v3.models.names import TrimmedName
from dk_results.services.snapshot_v3.models.numbers import FiniteFloat
from dk_results.services.snapshot_v3.models.rules import NonBlankNonEmptyStr, broken_rule
from dk_results.services.snapshot_v3.normalize import LOCKED_PLAYER_NAME


class VipLineupSlot(ContractModel):
    """One roster slot in a VIP's `players_live`.

    A revealed player carries `player_key` when resolvable, `salary` when known
    and `is_live`. A locked slot (a player DraftKings has not revealed) is
    `{slot, player_name: "LOCKED 🔒", is_locked: true}` and carries none of those.
    """

    slot: NonBlankNonEmptyStr
    player_name: TrimmedName
    player_key: StrictStr = omittable()
    salary: StrictInt = omittable()
    is_live: StrictBool = omittable()
    is_locked: StrictBool = omittable()

    @model_validator(mode="after")
    def _locked_slot_reveals_nothing(self) -> VipLineupSlot:
        if self.player_name == LOCKED_PLAYER_NAME and self.is_locked is not True:
            raise broken_rule("is_locked", "must be true for locked slot")
        if self.is_locked:
            for field in ("player_key", "salary", "is_live"):
                if getattr(self, field) is not None:
                    raise broken_rule(field, "is forbidden for locked slot")
        return self


class VipLineupRow(ContractModel):
    """One tracked VIP's lineup in `contest.vip_lineups`.

    Every field is omitted when the source cannot supply it; none is ever null.
    """

    display_name: StrictStr = omittable()
    entry_key: StrictStr = omittable()
    vip_entry_key: StrictStr = omittable()
    rank: StrictInt = omittable()
    points: FiniteFloat = omittable()
    pmr: FiniteFloat = omittable()
    players_live: list[VipLineupSlot] = omittable()
