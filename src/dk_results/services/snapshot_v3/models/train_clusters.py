"""Contract for `contest.train_clusters` rows. Loosely typed for now; a later change models it field by field."""

from __future__ import annotations

from dk_results.services.snapshot_v3.models.base import LooseSection


class TrainCluster(LooseSection):
    """One train in `contest.train_clusters`: entries sharing points, pmr and visible lineup.

    Hidden pregame players may differ.

    `cluster_id` is unique within a contest and stable across snapshots while the train's entries are. Clusters that
    would share an id keep it only for the one holding the smallest entry key; the others take
    `sha1(lineup_signature + "|" + smallest entry key)[:12]`.
    """
