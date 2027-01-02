"""Contract for `contest.train_clusters` rows. Loosely typed for now; a later change models it field by field."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Annotated

from pydantic import Field, StrictBool, StrictInt, model_validator

from dk_results.services.snapshot_v3.models.base import ContractModel, LooseSection, omittable
from dk_results.services.snapshot_v3.models.names import TrimmedName
from dk_results.services.snapshot_v3.models.numbers import NonEmptyStr
from dk_results.services.snapshot_v3.models.rules import NonBlankNonEmptyStr, broken_rule


class TrainSlot(ContractModel):
    """One roster slot in a train's `lineup`.

    A revealed player carries `player_name`, spelled as in `players[]`, `player_key` when resolvable and the slot's own
    `salary` when known. A locked slot (a player DraftKings has not revealed) is `{slot, is_locked: true}`.
    """

    slot: NonBlankNonEmptyStr
    is_locked: StrictBool
    player_name: TrimmedName = omittable()
    player_key: NonEmptyStr = omittable()
    salary: StrictInt = omittable()

    @model_validator(mode="after")
    def _only_a_revealed_slot_has_a_player(self) -> TrainSlot:
        if self.is_locked:
            for field in ("player_name", "player_key", "salary"):
                if getattr(self, field) is not None:
                    raise broken_rule(field, "is forbidden for locked slot")
        elif self.player_name is None:
            raise broken_rule("player_name", "is required")
        return self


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

    @model_validator(mode="after")
    def _sample_entries_are_in_the_train(self) -> TrainCluster:
        extra = self.model_extra or {}
        entry_keys = extra.get("entry_keys") or []
        if not isinstance(entry_keys, Iterable):
            raise broken_rule("entry_keys", "must be a list")
        known = {str(key) for key in entry_keys if key not in (None, "")}
        for index, key in _sample_keys(extra.get("sample_entries")):
            if str(key) not in known:
                raise broken_rule(f"sample_entries[{index}].entry_key", "must match entry_keys")
        return self


def _sample_keys(samples: object) -> list[tuple[int, object]]:
    """Each sample entry that names an entry key, with its position; other shapes name none."""
    if not isinstance(samples, list):
        return []
    keys = [(index, sample.get("entry_key")) for index, sample in enumerate(samples) if isinstance(sample, dict)]
    return [(index, key) for index, key in keys if key not in (None, "")]
