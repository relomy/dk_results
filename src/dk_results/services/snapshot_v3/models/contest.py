"""Contract for one contest in a sport payload's `contests`."""

from __future__ import annotations

from typing import Annotated

from pydantic import Field, StrictInt, model_validator

from dk_results.services.snapshot_v3.models.base import ContractModel, omittable
from dk_results.services.snapshot_v3.models.live_metrics import LiveMetrics
from dk_results.services.snapshot_v3.models.metrics import ContestMetrics
from dk_results.services.snapshot_v3.models.ownership_watchlist import OwnershipWatchlist
from dk_results.services.snapshot_v3.models.rules import IsoTimestampStr, NonBlankStr, broken_rule
from dk_results.services.snapshot_v3.models.standings import StandingsRow
from dk_results.services.snapshot_v3.models.train_clusters import TrainCluster
from dk_results.services.snapshot_v3.models.vip_lineups import VipLineupRow


class Contest(ContractModel):
    """One DraftKings contest with its standings, VIP lineups and metrics."""

    contest_id: NonBlankStr
    contest_key: NonBlankStr
    name: NonBlankStr
    sport: NonBlankStr
    contest_type: NonBlankStr
    start_time: IsoTimestampStr
    state: NonBlankStr
    currency: NonBlankStr
    max_entries: StrictInt
    max_entries_per_user: StrictInt | None
    entry_fee_cents: StrictInt
    prize_pool_cents: StrictInt
    completed_at: IsoTimestampStr = omittable(
        "ISO-8601 UTC timestamp (YYYY-MM-DDTHH:MM:SSZ, the snapshot_at format) of when the producer first observed "
        "the contest completed."
    )
    positions_paid: Annotated[StrictInt, Field(ge=1)] = omittable()
    standings: list[StandingsRow]
    vip_lineups: list[VipLineupRow]
    train_clusters: list[TrainCluster]
    ownership_watchlist: OwnershipWatchlist = omittable()
    live_metrics: LiveMetrics = omittable()
    metrics: ContestMetrics = omittable()

    @model_validator(mode="after")
    def _rows_belong_to_this_contest(self) -> Contest:
        """A standings or train row need not name its contest; one that does names this one."""
        for section, rows in (("standings", self.standings), ("train_clusters", self.train_clusters)):
            for index, row in enumerate(rows):
                row_contest_id = (row.model_extra or {}).get("contest_id")
                if row_contest_id is not None and str(row_contest_id) != self.contest_id:
                    raise broken_rule(f"{section}[{index}].contest_id", "must match contest_id")
        return self

    @model_validator(mode="after")
    def _non_cashing_fits_below_the_paid_positions(self) -> Contest:
        """Users below the cash line cannot outnumber the entries beyond the paid positions.

        The envelope carries no separate entry count, so `max_entries` (never below the real
        entry count) stands in for it, which can only loosen the bound. Skipped when
        `positions_paid` or the non-cashing metric is absent.
        """
        non_cashing = self.metrics.non_cashing if self.metrics else None
        if non_cashing is None or self.positions_paid is None:
            return self
        ceiling = max(self.max_entries - self.positions_paid, 0)
        if non_cashing.users_not_cashing > ceiling:
            raise ValueError(
                f"metrics.non_cashing.users_not_cashing ({non_cashing.users_not_cashing}) exceeds "
                f"max_entries ({self.max_entries}) minus positions_paid ({self.positions_paid})"
            )
        return self
