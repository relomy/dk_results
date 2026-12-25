# A typed `ContestRow` at the `get_contest_by_id` read

> **Superseded in part by the full-row update below.** The Consequence section's
> by-id DB read that leaves the trailing fields `None` is historical design. The
> read now returns the full row, including `completed_at`.

`ContestDatabase.get_contest_by_id` now returns a frozen `ContestRow` dataclass
instead of a bare positional tuple, and the snapshot collector's
`_contest_row_from_detail` builds the same type. This removes the `len()`/magic-index
ladder in `_collect_source_snapshot`, where the contest row's column *count* was a
hand-checked runtime invariant reconciling a 7-column DB read against an 11-field
DK-detail fallback (issue #75, finding 4). Field access is now by name, and a
column reorder in the query surfaces as a type/field error rather than silently
corrupting downstream fields.

## Scope: one projection, deliberately

`ContestDatabase` exposes **six** contest-row queries, each a *different* column
projection in a different order (`get_incomplete_contests` is a 9-column shape,
`get_live_contest` a 5-column one, `get_live_contest_candidates` a 6-column one,
etc.). There is no single universal "contest row" to unify them. We typed only
`get_contest_by_id` — the read the collector's selection ladder actually consumes —
rather than typing all six at once (a large, mechanical change beyond a
maintainability pass) or leaving the ladder in place with a comment (loses the
type-checked shape the finding asked for). The other five projections stay tuples
until a caller's clarity earns the same treatment.

## Consequence

`ContestRow`'s four trailing fields (`contest_state`, `contest_completed`,
`prize_pool`, `max_entries_per_user`) are populated only by the DK-detail
constructor and default to `None` on a by-id DB read — the shape is a superset of
the DB query so both sources produce one type. Scalar fields stay `Any`: the values
are the heterogeneous scalars SQLite and the DK payload return, and the win is the
*named, ordered* shape, not per-field precision.

## Update: full row at the by-id read (issue #331, 2026-12-10)

`get_contest_by_id` now selects `status`, `completed`, `total_prizes`, `max_entry_count`
and `completed_at` as well, and fills `contest_state`, `contest_completed`,
`prize_pool`, `max_entries_per_user` and a new trailing `completed_at` field. A
`ContestRow` is complete whichever source built it: the DraftKings-detail constructor
fills the same fields, except `completed_at`, which a detail does not carry. Its
`_first_not_blank` already turns blank prize-pool and per-user values into `None`,
and the database columns are `INTEGER NOT NULL`, so no normalisation sits between
either source and the snapshot.

The snapshot collector's contest DB port therefore shrinks to three methods: this
read, `get_live_contest_candidates` and `close`. The candidates read returns
`LiveContestCandidate` rows, a second named projection, in selection order, so the
primary live contest is its first entry. The separate state, contract-metadata and
`completed_at` reads, and the collector's merge of their results over the row, are
gone. `get_live_contest` and its other projections are unchanged and stay tuples.
ADR-0015 still holds: the collector emits the stored `completed_at`.

## Update: dk_results owns the `contests` table (issue #436, step 1 of #393, 2026-12-19)

dk_results owns the shared `contests` table: its schema, every write and its live-selection rule.
`ContestDatabase.ensure_schema` is the table's only definition; no dk_results CLI calls dfs-common's
`init_schema` or `upsert_contests` any more, and `find_new_double_ups` inserts through
`ContestDatabase.insert_contests`. A database created by dk_results has no `updated_at` column and no
`schema_version` table; one that already has `updated_at` keeps it, inert. dfs-common's mirrored schema
and its writers were deleted on 2026-12-25 (relomy/dfs-common#44); it keeps only a read.
