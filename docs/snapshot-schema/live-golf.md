# Snapshot schema 3: Live golf

Split out of [`docs/SNAPSHOT_SCHEMA.md`](../SNAPSHOT_SCHEMA.md), which holds the
contract, constraints, compatibility gate, rules that apply to every metric and
the Breaking changes log. Terms (**Live golf**, **Golfer match**, **Cut
distribution**) are defined in `GLOSSARY.md`; why the data comes through
read_datagolf is in
[ADR-0021](../adr/0021-live-golf-from-read-datagolf-library.md).

## `players[].live_golf`

One optional object on a golf pool row: DataGolf's in-tournament state for that
golfer. It is present only on a row of a golf sport payload (`GOLF`, `PGAMain`,
`PGAWeekend`, `PGAShowdown`, `WeekendGolf`) whose golfer matches a DataGolf
golfer, and only when the DataGolf fetch succeeded.

| Field | Type | Meaning and omission rule |
|---|---|---|
| `as_of` | string, required | DataGolf's update time, ISO 8601 UTC, whole seconds. The same value on every row of a build. |
| `matched_by` | `exact`, `correction` or `fuzzy`, required | How the Golfer match was made. Only `exact` is emitted today. |
| `dg_id` | integer, optional | DataGolf's golfer id, present whenever DataGolf sends it. A match never requires it. |
| `dg_name` | string, optional | DataGolf's name as sent ("Last, First"). Present exactly when `matched_by` is not `exact`, so not emitted today. |
| `position` | string, optional | Leaderboard position as sent: `"3"`, `"T63"`, `"WD"`. Omitted when empty. |
| `score_to_par` | number, optional | Total score to par (`-7`). Omitted for `WD`. |
| `today` | number, optional | Today's score to par. Omitted when not finite (DataGolf sends `NaN`) and for `WD`. |
| `thru` | string, optional | Holes completed today as sent (`"F"`, `"9"`). Omitted when `"0"`, `"-"` or empty, and for `WD`. |
| `tee_time` | string, optional | DataGolf's tee time as sent (`"9:55"`), only for a golfer who has not started (`thru` `"0"`) with a tee time other than `"-"`. Omitted for `WD`. At most one of `thru` and `tee_time` is present. |
| `make_cut_pct` | number 0–100, optional | Chance of making the cut. Present only while a [cut is in play](#live_cut). |
| `win_pct`, `top5_pct`, `top10_pct`, `top20_pct` | number 0–100, optional | Chance of winning, or of a top-5, top-10 or top-20 finish. |

Every optional field is omitted, never null.

The `_pct` fields are [percentage points](../SNAPSHOT_SCHEMA.md#rules-that-apply-to-every-metric):
DataGolf sends fractions, which the producer multiplies by 100, rounds to two
decimals and clamps to [0, 100] (DataGolf can send a hair over 1). A field is
omitted when DataGolf sends no finite number for it. They come from DataGolf's
plain fields, not the dead-heat (`_dh`) or pre-tournament (`_start`) ones. They
are not omitted for `WD`: whatever finite number DataGolf sends is carried.

## `live_cut`

One optional object on a golf sport payload, next to `players[]`: the
tournament's **Cut distribution**. The producer does not compute the
**Projected cut**.

| Field | Type | Meaning |
|---|---|---|
| `distribution` | array, required, at least 1 entry | `{score_to_par, pct}` entries sorted by `score_to_par`, ascending. `pct` (0–100, converted as above) is the chance the cut falls at that score. |
| `as_of` | string, required | DataGolf's update time, as on `live_golf`. |

A cut is in play unless DataGolf's `cut_info.cut` is `"no"`; a missing
`cut_info` counts as no cut. DataGolf sends `cuts` entries even with no cut, so
they are not the gate. This rule is unverified after the cut is made at a
regular event.

`live_cut` is omitted, with no warning, when:

- no cut is in play (`make_cut_pct` is omitted too);
- no `cuts` entry has both a finite score and a finite probability;
- the DataGolf fetch failed;
- no row of the payload's `players[]` carries `live_golf`.

## Golfer match

A golfer matches when the DraftKings name and the DataGolf name are equal under
read_datagolf's name normalization (accents, "Last, First" order, suffixes such
as Jr and III, and punctuation do not count). A normalized name that two
DataGolf golfers share matches no one. An unmatched golfer's row has no
`live_golf`.

## Fetch

The producer asks DataGolf at most once per snapshot build, and only when the
build has a golf sport payload. The request has a 5 second time limit and no
retries. The limit applies to the connection and to each read, not to the whole
response. When the fetch or parse fails, every golf payload of that build leaves
out `live_golf` and `live_cut`, and the snapshot still publishes.

## No presence rules

Live golf has no [presence rules](../SNAPSHOT_SCHEMA.md#presence_warnings): an
unmatched golfer or a DataGolf outage is an expected, external condition, so it
adds no `presence_warnings`. Why data is missing is only in the producer's log
([Live golf skip reasons](../OPERATIONS.md#live-golf-skip-reasons)).
