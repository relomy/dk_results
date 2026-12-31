"""End-to-end snapshot v3 envelope orchestration."""

from __future__ import annotations

import datetime
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, ExitStack
from functools import partial
from typing import Any

from dk_results import clock
from dk_results.domain.sport import get_sport_choices
from dk_results.services.snapshot_v3.builder import build_sport_payload
from dk_results.services.snapshot_v3.bundle import SourceBundle
from dk_results.services.snapshot_v3.collector import collect_snapshot, production_sources
from dk_results.services.snapshot_v3.constants import DEFAULT_STANDINGS_LIMIT
from dk_results.services.snapshot_v3.contracts import SCHEMA_VERSION
from dk_results.services.snapshot_v3.live_golf import production_live_golf
from dk_results.services.snapshot_v3.models.envelope import contract_violations
from dk_results.services.snapshot_v3.normalize import to_utc_iso
from dk_results.services.snapshot_v3.ports import SnapshotDkPort, SnapshotSources
from dk_results.services.snapshot_v3.serialize import normalize_rfc3339_utc_seconds
from dk_results.services.snapshot_v3.validate import collect_presence_warnings, validate_v3_envelope


def normalize_sport_name(raw: str) -> str:
    value = (raw or "").strip().upper()
    choices = {name.upper(): sport for name, sport in get_sport_choices().items()}
    if value not in choices:
        raise ValueError(f"Unsupported sport: {raw}")
    return choices[value].name


def _resolved_generated_at(generated_at: str | None) -> str:
    # Known exception to the clock.py rule: without ``generated_at`` the envelope is stamped when it is built,
    # a few seconds after the run started. Changing that changes feed output, so it is left as it was.
    if generated_at:
        return normalize_rfc3339_utc_seconds(generated_at)
    fallback = to_utc_iso(clock.now(datetime.UTC))
    if fallback is None:
        return clock.now(datetime.UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    return fallback


def production_sources_with_live_golf(
    now: datetime.datetime, dk: SnapshotDkPort | None = None
) -> AbstractContextManager[SnapshotSources]:
    """Today's production sources, with one Live golf source over the real DataGolf.

    ``dk`` replaces the real DraftKings client (a feed run recording its calls); everything else is unchanged.
    """
    return production_sources(now=now, dk=dk, live_golf=production_live_golf())


def _no_sources() -> AbstractContextManager[SnapshotSources]:
    raise ValueError("open_sources is required without a collector")


def _upcoming_field(upcoming: Mapping[str, Mapping[str, Any]] | None) -> dict[str, Any]:
    """The envelope's ``upcoming_contests``, omitted (never null or empty) when there is none."""
    return {"upcoming_contests": {sport: dict(entry) for sport, entry in upcoming.items()}} if upcoming else {}


def build_snapshot_v3_envelope(
    selected_contests: dict[str, int | None],
    *,
    standings_limit: int = DEFAULT_STANDINGS_LIMIT,
    generated_at: str | None = None,
    producer_commit: str | None = None,
    collector: Callable[..., SourceBundle] | None = None,
    open_sources: Callable[[], AbstractContextManager[SnapshotSources]] = _no_sources,
    upcoming_contests: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build and validate the envelope for ``selected_contests``.

    Without a ``collector``, the build opens its sources once through ``open_sources`` (required then), so every
    golf payload shares one DataGolf fetch. A ``collector`` replaces collection, and ``open_sources`` is unused.
    """
    resolved_generated_at = _resolved_generated_at(generated_at)
    sports: dict[str, Any] = {}

    with ExitStack() as stack:
        if collector is None:
            sources = stack.enter_context(open_sources())
            collector = partial(collect_snapshot, sources=sources)

        for sport_name in sorted(selected_contests):
            bundle = collector(
                sport=sport_name,
                contest_id=selected_contests[sport_name],
                standings_limit=standings_limit,
            )
            sports[sport_name.lower()] = build_sport_payload(bundle, resolved_generated_at)

    envelope = {
        "schema_version": SCHEMA_VERSION,
        "snapshot_at": resolved_generated_at,
        "generated_at": resolved_generated_at,
        "producer_commit": producer_commit,
        "sports": sports,
        # Empty until the presence rules run below; the contract requires the field.
        "presence_warnings": [],
        **_upcoming_field(upcoming_contests),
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
