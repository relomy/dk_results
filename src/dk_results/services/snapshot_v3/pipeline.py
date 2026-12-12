"""End-to-end snapshot v3 envelope orchestration."""

from __future__ import annotations

import datetime
from collections.abc import Callable
from contextlib import AbstractContextManager, ExitStack
from functools import partial
from typing import Any

from dk_results.domain.sport import get_sport_choices
from dk_results.services.snapshot_v3.builder import build_sport_payload
from dk_results.services.snapshot_v3.bundle import SourceBundle, to_legacy_dict
from dk_results.services.snapshot_v3.collector import CollectedSnapshot, collect_snapshot, production_sources
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.contracts import SCHEMA_VERSION
from dk_results.services.snapshot_v3.derive import (
    derive_avg_salary_per_player_remaining,
    derive_distance_to_cash,
    derive_non_cashing,
    derive_ownership_summary,
    derive_threat,
)
from dk_results.services.snapshot_v3.live_golf import production_live_golf
from dk_results.services.snapshot_v3.models.envelope import contract_violations
from dk_results.services.snapshot_v3.normalize import to_utc_iso
from dk_results.services.snapshot_v3.ports import SnapshotSources
from dk_results.services.snapshot_v3.serialize import normalize_rfc3339_utc_seconds
from dk_results.services.snapshot_v3.validate import collect_presence_warnings, validate_v3_envelope


def normalize_sport_name(raw: str) -> str:
    value = (raw or "").strip().upper()
    choices = {name.upper(): sport for name, sport in get_sport_choices().items()}
    if value not in choices:
        raise ValueError(f"Unsupported sport: {raw}")
    return choices[value].name


def _resolved_generated_at(generated_at: str | None) -> str:
    if generated_at:
        return normalize_rfc3339_utc_seconds(generated_at)
    fallback = to_utc_iso(datetime.datetime.now(datetime.UTC))
    if fallback is None:
        return datetime.datetime.now(datetime.UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    return fallback


def _build_single_sport_payload(
    *,
    sport: str,
    contest_id: int | None,
    standings_limit: int,
    generated_at: str,
    collector: Callable[..., dict[str, Any] | SourceBundle | CollectedSnapshot],
) -> dict[str, Any]:
    collected = collector(
        sport=sport,
        contest_id=contest_id,
        standings_limit=standings_limit,
    )
    if isinstance(collected, SourceBundle):
        raw_bundle = to_legacy_dict(collected)
    else:
        raw_bundle = collected.as_dict() if isinstance(collected, CollectedSnapshot) else collected
    derived = {
        "avg_salary_per_player_remaining": derive_avg_salary_per_player_remaining(raw_bundle),
        "distance_to_cash": derive_distance_to_cash(raw_bundle),
        "non_cashing": derive_non_cashing(raw_bundle),
        "ownership_summary": derive_ownership_summary(raw_bundle),
        "threat": derive_threat(raw_bundle),
    }
    return build_sport_payload(raw_bundle, derived=derived, generated_at=generated_at)


def _production_sources_with_live_golf() -> AbstractContextManager[SnapshotSources]:
    """Today's production sources, with one Live golf source over the real DataGolf."""
    return production_sources(live_golf=production_live_golf())


def build_snapshot_v3_envelope(
    selected_contests: dict[str, int | None],
    *,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    generated_at: str | None = None,
    producer_commit: str | None = None,
    collector: Callable[..., dict[str, Any] | SourceBundle | CollectedSnapshot] | None = None,
    open_sources: Callable[[], AbstractContextManager[SnapshotSources]] = _production_sources_with_live_golf,
) -> dict[str, Any]:
    """Build and validate the envelope for ``selected_contests``.

    Without a ``collector``, the build opens its sources once through ``open_sources``, so every golf
    payload shares one DataGolf fetch. A ``collector`` replaces collection, and ``open_sources`` is unused.
    """
    resolved_generated_at = _resolved_generated_at(generated_at)
    sports: dict[str, Any] = {}

    with ExitStack() as stack:
        if collector is None:
            sources = stack.enter_context(open_sources())
            collector = partial(collect_snapshot, sources=sources)

        for sport_name in sorted(selected_contests):
            contest_id = selected_contests[sport_name]
            sports[sport_name.lower()] = _build_single_sport_payload(
                sport=sport_name,
                contest_id=contest_id,
                standings_limit=standings_limit,
                generated_at=resolved_generated_at,
                collector=collector,
            )

    envelope = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_at": resolved_generated_at,
        "generated_at": resolved_generated_at,
        "producer_commit": producer_commit,
        "sports": sports,
        # Empty until the presence rules run below; the contract requires the field.
        "presence_warnings": [],
    }

    # Shape and the hand-written validator block publishing. The contract models check shape
    # first; the validator, which covers what the models don't type yet plus cross-field
    # coherence, runs only once they pass, so one fault is reported once. Presence rules never
    # block: they only record warnings.
    violations = contract_violations(envelope) or validate_v3_envelope(envelope)
    if violations:
        joined = ",".join(violations)
        raise ValueError(f"Snapshot v3 validation failed: {joined}")

    envelope["presence_warnings"] = collect_presence_warnings(envelope)
    return envelope
