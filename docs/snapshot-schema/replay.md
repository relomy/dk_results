# Snapshot schema 3: contest replay

Split out of [`docs/SNAPSHOT_SCHEMA.md`](../SNAPSHOT_SCHEMA.md). This object is
part of the producer-owned contract of
[ADR-0014](../adr/0014-producer-owned-snapshot-contract.md) but is not an
envelope. Its shape is **`contract/replay.schema.json`**, exported from
`src/dk_results/contest_replay/models.py` with
`uv run python export_snapshot_schema.py --replay`. CI runs the same
[compatibility gate](../SNAPSHOT_SCHEMA.md#compatibility-gate) on it, and a
breaking change is logged in the same Breaking changes log.
`contract/replay-goldens/*.json` are synthetic examples the producer builds in
its tests (`showdown-live.json` is a live file). The [list of
replays](#resultsreplaysjson) has its own schema and golden.

## `results/replay/<contest_id>.json`

How one completed contest went for each VIP, built from the stored snapshots by
`contest_replay.py` ([operations](../OPERATIONS.md#contest-replays)). It is
written without indentation and, once written, is not rebuilt.

| Field | Meaning |
|---|---|
| `schema_version` | `1`. |
| `contest_id`, `sport`, `contest_name`, `start_time`, `paid_places` | As in the contest's last snapshot; `sport` is the snapshot's sport key. |
| `completed_at` | From the snapshots, `results/recent.json` or the contest database; null when none says. |
| `ends_final` | False when no snapshot of the completed contest exists, for example when the feed switched to another contest mid-slate. The replay then stops early. |
| `entry_count` | From `results/recent.json`; null when the contest isn't there. |
| `steps[]` | `at` (the snapshot's `snapshot_at`), `cash_points` (the cash line, or null) and `gap_before`. |
| `players{}` | By `player_key`, every player a VIP rostered at any step. `points` (without the Captain multiplier) and `status` (`upcoming`, `live`, `final` or null) hold one value per step. |
| `vips[]` | `entry_key`, `name`, per-step `points` and `rank` (null where the snapshot lacked the VIP), `lineups` and `turning_points`. Ordered by final rank. |

## Steps

One step per stored snapshot of the contest from its `start_time` on, as the
newest snapshot gives it (a start that moves later drops earlier steps, and one
that moves back returns them), up to and including the first
snapshot that shows it completed with a cash line and, where it has VIPs, their
points. A completed snapshot lacking those is used only if no later one has
them. No step is invented. A contest with fewer than 12 such snapshots gets no
file. The first step can be well after `start_time`, when the feed picked the
contest up late. A file is not made for a contest whose start the bucket has
already deleted. `gap_before` is true when
more than 12 minutes passed between two stored snapshots just before the step.

Above 200 snapshots, the steps are thinned to 200: the first, the last, every
turning point and both sides of each gap are kept, and the rest are spread
evenly. If the gaps alone would not fit, an even selection of their sides is
kept. `gap_before` is judged before thinning, and a gap before a dropped step
moves to the next kept one. With so many VIPs that their turning points alone
pass 200, the smallest changes are dropped.

## Lineups

A new item only when the set of slots changes: a hidden player is revealed or a
player is swapped. `from_step` is the first step showing it. A hidden slot has a
null `player_key`. `multiplier` is 1.5 for `CPT`, else 1.

## Turning points

The margin is the VIP's points minus `cash_points`; it is unknown while the cash
line is null or 0. A margin of 0 or more is in the cash.

- **Crossing** (`into_cash`, `out_of_cash`): the margin changes side and every
  of the next three known margins is on the new side. A crossing on one of
  the last steps needs only the steps there are.
- **Change** (`gain`, `loss`): otherwise, a change in margin from the previous
  known one of at least 10 points in `mlb`, `mlbshowdown`, `cfb`,
  `nflshowdown` and `nbashowdown`, and 8 in every other sport.
- At most seven per VIP and at least four steps apart (proportionally further
  when the steps are thinned, so the published spacing is approximate).
  Crossings are taken first, then the largest changes.
- `player`: on the way up, the rostered player whose gain since the previous
  step, Captain multiplier counted, was largest. On the way down, the player the
  VIP didn't have whose gain times ownership was largest. Null when no such
  player scored. `gained` is the player's own points. A player no VIP rostered
  is not in `players`.

A turning point says points changed, not what happened in the game.

## A VIP with several entries

The replay follows what the snapshots do. A VIP is matched by the exact
standings name, ignoring case, so a snapshot holds one entry per listed name. The
replay has one `vips` item per `entry_key` the snapshots carried and merges
none: if the entry followed under a name changes mid-slate, both appear, each
null where it wasn't followed.

## `results/live-replay/<contest_id>.json`

The same contest while it runs, built by `live_replay.py`
([operations](../OPERATIONS.md#live-replays)) after each snapshot. The shape and
the rules above apply, except:

| Field | In a live file |
|---|---|
| `live` | `true`, in every live file including the last. A finished file never has it. |
| `ends_final` | False while the contest runs. True once a snapshot shows it completed with a cash line and VIP points, or, when only a snapshot lacking them does, 18 hours after `completed_at`. |
| `entry_count` | The `max_entries` of the newest snapshot taken in: the contest's maximum, which can exceed the real field. Null when absent. The finished file has the real count. |

- The first file is published at the second step; the 12-snapshot minimum is for
  finished replays.
- Steps are only added from stored snapshots, so a file that stops growing keeps
  its last `steps[].at`. That happens when the feed leaves the contest, the
  contest is cancelled or the job stops.
- Thinning is redone from the whole history each time, so an update may drop
  steps an earlier one had, and turning points can be replaced. `entry_key`
  stays the same.
- The finished file takes over when it exists. The live file is not deleted by
  the job; some contests never get a finished one.

## `results/replays.json`

The contests that have a replay file, newest first, with how each VIP did, so
a reader can list them without opening every file. Its shape is
**`contract/replay-list.schema.json`**
(`uv run python export_snapshot_schema.py --replay-list`), under the same
compatibility gate and Breaking changes log. The synthetic example is
`contract/replay-list-goldens/replays.json`. It is written without indentation,
only when it changes. A missing object means no list has been written yet.

| Field | Meaning |
|---|---|
| `schema_version` | `1`. |
| `replays[]` | One item per contest, newest first by `completed_at`, or `start_time` where that is null. |

### `replays[]`

| Field | Meaning |
|---|---|
| `contest_id`, `sport`, `contest_name`, `start_time`, `completed_at`, `ends_final`, `paid_places`, `entry_count` | As in the replay file the item is for. |
| `live` | `true` when that file is the live one; absent for a finished one. |
| `expires_at` | When the item goes, ISO 8601 UTC: 364 days after `completed_at` (29 days for a live item), or after the last step when `completed_at` is null. A reader may hide an item past it. |
| `vips[]` | `entry_key`, `name`, `margin` (points minus the cash line at the last step, to 2 decimals; null when either is unknown or the line is 0) and `rank` (at the last step, or null). Ordered as in the replay file, by final rank; empty when the contest has no VIPs. |

A VIP is in the cash when `margin` is 0 or more. With `ends_final` false the
replay stops early, so margins and ranks are not the contest's final ones.

### What is listed

- `live_replay.py` adds a contest once its live file has `ends_final` true. A
  running contest is not listed.
- `contest_replay.py` adds a contest when it publishes the finished file, and
  again from any file it finds already published. A finished item replaces a
  live one and is never replaced by it.
- An item goes a day before the bucket's rule can delete its file, on the
  next update of the list; the daily finished job makes one.
