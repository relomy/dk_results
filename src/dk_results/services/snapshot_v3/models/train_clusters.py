"""Contract for `contest.train_clusters` rows. Loosely typed for now; a later change models it field by field."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StrictBool, StrictInt

from dk_results.services.snapshot_v3.models.base import ContractModel, LooseSection, omittable
from dk_results.services.snapshot_v3.models.names import TrimmedName
from dk_results.services.snapshot_v3.models.numbers import NonEmptyStr


class TrainSlot(ContractModel):
    """One roster slot in a train's `lineup`.

    A revealed player carries `player_name`, spelled as in `players[]`, `player_key` when resolvable and the slot's own
    `salary` when known. A locked slot (a player DraftKings has not revealed) is `{slot, is_locked: true}`.
    """

    slot: NonEmptyStr
    is_locked: StrictBool
    player_name: TrimmedName = omittable()
    player_key: NonEmptyStr = omittable()
    salary: StrictInt = omittable()


class TrainCluster(LooseSection):
    """One train in `contest.train_clusters`: entries sharing points, pmr and visible lineup.

    Hidden pregame players may differ.

    `cluster_id` is unique within a contest and stable across snapshots while the train's entries are. Clusters that
    would share an id keep it only for the one holding the smallest entry key; the others take
    `sha1(lineup_signature + "|" + smallest entry key)[:12]`.

    `lineup` is one member's, in roster order, and is omitted when the full roster cannot be built. The others hold the
    same visible players and Captain, possibly in different slots or with different slots hidden.
    """

    lineup: Annotated[list[TrainSlot], Field(min_length=1)] = omittable()
