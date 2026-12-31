# Snapshot feed to the dashboard

Part of the [glossary](../../GLOSSARY.md); terms shared across areas live there.

**Snapshot feed**:
The scheduled job that publishes snapshot artifacts to the object store the dashboard reads, each cycle running build → publish → load. Module: `snapshot_feed.py`; see ADR-0007.

**Snapshot artifact**:
The canonical schema-3 multi-sport JSON envelope produced for downstream consumers. Rollback restores a known-good artifact or producer version; it does not require runtime compatibility with retired schemas.

**Snapshot collector**:
The collect step of the snapshot pipeline: resolves one contest and gathers its DraftKings and `ContestDatabase` data into one **Source bundle** for derive and build. Module: `services/snapshot_v3/collector.py` (IO and orchestration); its pure parts are in `bundle.py`, `contest_selection.py`, `sections.py`, `source_bundle.py` and `vip_normalize.py`.

**Source bundle**:
Everything the **Snapshot collector** hands to build for one contest: the frozen `SourceBundle`, each fact under one name and in published units (cents, UTC). Module: `services/snapshot_v3/bundle.py`; it is assembled in `source_bundle.py`.
_Avoid_: raw bundle, collected bundle.

**Sport payload**:
One sport's section of the **Snapshot artifact**, built from one **Source bundle**. The snapshot pipeline's build step, `build_sport_payload(bundle, generated_at)`, returns it and runs every derive step; the pipeline calls it once per sport. Module: `services/snapshot_v3/builder.py`; the derive steps are in `derive.py`.

**`SnapshotSources`**:
Everything the **Snapshot collector** reads from outside, passed to `collect_snapshot` as one frozen value: the DraftKings and contest DB ports, a `now` clock, the salary directory, the VIP list and the **Live golf** source. Omitted, the collector builds today's production sources (`production_sources`), with no Live golf. Tests pass fakes and values here; the standings parser and VIP lineup fetcher still run for real. Module: `services/snapshot_v3/ports.py`.
_Avoid_: patching collector module globals (`SALARY_DIR`, `load_vips`, the internal collect function).

**Object store**:
The keyed JSON store the feed loads into and the dashboard reads from. Modules: `feed/object_store.py`, `feed/r2.py`.
_Avoid_: `wrangler` (rejected in ADR-0007); the dashboard's HTTP API (a separate read edge; the feed writes object keys, not `/api/*`).

**Latest pointer**:
`latest.json`, naming the current snapshot key plus the today/yesterday manifest paths. It only ever names a snapshot already in the object store.

**Day manifest**:
`manifest/<date>.json`, the list of one UTC day's snapshots, kept in the object store.
_Avoid_: local snapshot state on the Pi (the object store is the source of truth; the one exception is the live replay job's per-contest history, which is rebuilt from the object store when lost).

**Producer commit**:
The dk_results commit that built a snapshot artifact, or unknown when it cannot be told (such as a checkout with uncommitted changes).
_Avoid_: producer version, build ID.

**Completed at**:
The UTC moment the producer first observed DraftKings reporting a contest `COMPLETED`; it never changes afterwards. An observation time, not DraftKings' real end time. Unset for contests not yet completed, for cancelled contests, and for contests completed before it was recorded. A contest in the snapshot feed carries it only once completed.
_Avoid_: end time, finished at (they suggest DraftKings' own clock); the snapshot's `generated_at`.

**Completion window**:
How long after its completed at a completed contest stays in the snapshot feed for a sport with no live contest, or a just-started one without live data, so the **Final standings** remain landable. Live data for a contest in the same sport replaces it immediately.

**Upcoming contest**:
The contest a sport's snapshot names before there is live data for it: the one the "starting soon" alert picks, or one that has just started and has no live data yet (the **waiting window**, 3 hours). Published under `upcoming_contests`, outside the sport's payload.
_Avoid_: pending contest, next slate.

**Presence rule**:
An expectation that a snapshot field is filled, always or in a given game state (a cashing row has a payout; an in-progress player has stats). Strict before merge (the goldens test fails on any warning); never blocks publishing a live snapshot.
_Avoid_: required field (the schema's term), null check.

**Presence warning**:
A presence rule a published snapshot artifact broke, recorded in the artifact itself.
_Avoid_: validation error (those block publishing).
