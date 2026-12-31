# `completed_at` is stamped in the contest database, not derived from the object store

The dashboard needs to land on the most recently completed primary contest, so a `Contest` in the snapshot feed carries an optional `completed_at`: the UTC moment the producer first observed DraftKings reporting the contest `COMPLETED`.

We stamp it in the `contests` table, inside `ContestDatabase.update_contest` (the only writer of the `completed` flag), as `COALESCE(completed_at, now)` and only when the new status is `COMPLETED`. Stability is therefore a property of the write, not of any caller. `CANCELLED` contests are never stamped. Contests completed before the column existed stay unstamped and are never published as completed. The collector emits the stored value; the field is omitted otherwise.

This sits beside ADR-0007's "the object store is the source of truth" without contradicting it: the feed stays stateless about *snapshots*, but the contest database is already where completion is decided and is already read every cycle to select contests. It is contest state, not feed state.

A completed contest would otherwise never reach the feed, because selection filters on `completed=0`. `build_live_snapshot` therefore fills each sport with no live contest from `ContestDatabase.get_recently_completed_contest`, which applies the live-selection preference to `COMPLETED` contests whose `completed_at` is inside the **completion window** (18 hours). A live contest in the same sport always wins. `SportProcessor`, `CompletionProcessor` and `get_live_contest` are unchanged, so no sheet write or announcement runs for a completed contest.

Amended 2026-12-28: a sport also follows a contest with a VIP in it. The VIP scan marks the upcoming pick on its row (`contests.vip_followed`) while it has a saved VIP, so the choice is fixed at lock, and live selection and both completed reads put marked contests first. Among a day's marked contests the live pick takes the earliest start; the completed reads take the one that finished last, and none while one is unfinished, so a sport that moved on keeps the later contest. Deriving it from the saved scans at read time was rejected: the pick then moved with whatever else was live, and needed a per-sport age limit. Accepted cost: a marked contest that is never completed outranks unmarked ones until it is closed. Readers treat a database without the column as unmarked, since only `ensure_schema` adds it.

Amended 2026-12-31: the fill also covers a sport whose live contest started within the last 3 hours and has no readable standings yet, so the final stays until live data replaces it (ADR-0024).

## Considered options

- **Derive from the first `completed` snapshot in the manifest.** Keeps the database untouched, but every cycle walks manifests, and no snapshot is ever built for a completed contest without the selection change above, so it cannot work alone.
- **A DraftKings end time.** Nothing in the repository reads one, and it would couple the field to an undocumented upstream value.
- **Fallback through `SportProcessor.run`.** Rejected: it would re-run the destructive sheet write and bonus announcements for a finished contest.

## Consequences

- The window republishes near-identical snapshots each cycle until it closes. The window length is the knob.
- A completed contest's DraftKings data no longer changes, so the feed downloads it once: `feed/completed_cache.py` saves the fill's responses under `DFS_STATE_DIR/completed_contests/` on the first run and serves them for the rest of the window, then deletes the entry. Live contests are never cached.
- `completed_at` is the producer's observation time, so it lags DraftKings' actual end by up to one `CompletionProcessor` cycle.
- The `completed_at` column is added by `ContestDatabase.ensure_schema`, and `ensure_schema` is the table's only definition (ADR-0006 update). `update_contests` calls it before the completion job writes, so the job cannot write before the column exists even if `dkcontests` has not yet run on a legacy database.
- The feed's stale-cookie alert path calls `ContestDatabase.ensure_schema` before opening the notification store, so it also adds `completed_at` on a legacy database; the completed-contest fallback no longer logs a SQLite error while waiting for `update_contests` or `dkcontests` to run.
