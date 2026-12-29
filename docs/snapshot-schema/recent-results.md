# Snapshot schema 3: recent results

Split out of [`docs/SNAPSHOT_SCHEMA.md`](../SNAPSHOT_SCHEMA.md), which holds the
contract, constraints, compatibility gate and the Breaking changes log. This
object is part of the producer-owned contract of
[ADR-0014](../adr/0014-producer-owned-snapshot-contract.md), but it is not an
envelope: it has no pydantic model and no entry in
`contract/snapshot.schema.json`. This page is its only definition; a change to
it is announced in the Breaking changes log like any other.

## `results/recent.json`

One object holding every contest that finished in the last 30 days and has a
saved standings file. It exists for the dashboard's "My contests" page: the
published snapshots stop at the top 500 entries, keep a finished contest for 18
hours and do not say which snapshots hold final results.

`snapshot_feed` updates it after its normal upload step, on every run, live
contest or not. A failure there is logged and never stops the snapshot upload
or changes `latest.json`.

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | integer | `1`. |
| `contests` | array | Newest `completed_at` first. Empty when no contest qualifies. |

### `contests[]`

| Field | Type | Meaning |
|---|---|---|
| `contest_id` | string | DraftKings contest ID, as `contest.contest_id` in a snapshot. |
| `sport` | string | The sport name, as in the contests table (`NBA`, `NFLShowdown`). |
| `name` | string | DraftKings' contest name. |
| `start_time` | string or null | ISO 8601 UTC, whole seconds. |
| `completed_at` | string | `YYYY-MM-DDTHH:MM:SSZ`, when the producer first saw the contest `COMPLETED`. |
| `entry_fee_cents` | integer or null | Entry fee in US cents. |
| `entry_count` | integer | Entries in `entries`: the whole field, with no 500 limit. |
| `paid_places` | integer or null | The last paid place; null when DraftKings gave none. |
| `is_primary` | boolean | Always `true` for now: only each sport's primary contest is published. |
| `entries` | array | One per standings row, in standings order. |

### `contests[].entries[]`

| Field | Type | Meaning |
|---|---|---|
| `name` | string | The entry name as in the standings, including a multi-entry suffix such as `(2/150)`. |
| `rank` | integer | Rank in the final standings; tied entries share it. |
| `points` | number or null | Fantasy points; null when the standings show none. |
| `payout_cents` | integer or null | Cash paid, in US cents; null when it cannot be settled. |

## Which contests, and when

The primary contest is the one the feed would show for the sport when its
completion window is open, chosen once per sport and start day across all of the
day's draft groups: the followed VIP contest (the one the alerts were about,
with a VIP in it, when it locked; if several, the one that finished last),
else the contest at or above the sport's minimum entry fee with the highest fee,
then the most entries. A cancelled contest is not considered.
While that contest has not completed, no lower contest of the day is published
in its place.

A contest is added when it is not in the object yet, completed in the last 30
days and has a saved standings file (`contests/contest-standings-<id>.csv`). The
saved file is used when it is final, meaning no entry has time remaining.
Otherwise the standings are downloaded again; if they are still not final the
contest is not published and the next run tries it again. A contest that fails
is logged and tried again on the next run. Both stop two days after the contest
completed: standings that are still not final are then left out. A run adds at most 5 contests, newest
first, and makes at most 20 tries to find them: a contest that fails or is not
final costs a try, not an add, so a few stuck contests never keep the older ones
out. The first run therefore backfills the 30 days over a few runs without
delaying the feed. Contests whose `completed_at` is older than 30 days are dropped, and so is a
stored record that is not a contest in the format above. The
object is uploaded only when something was added or dropped, and a run with
nothing new makes no DraftKings call for results.

## Payouts

`payout_cents` is worked out from the final standings. DraftKings is not asked:
it drops a contest's leaderboard within weeks.

1. `0` when the entry's rank is below the last paid place (`paid_places`).
2. In a double-up (a name containing "Double Up") each paid place is worth the
   same share, prize pool / `paid_places`. Entries tied at a rank split the shares
   of the paid places they cover, rounded to the cent.
3. Otherwise `null`.

DraftKings hands out the leftover cents of a split, so a tied payout can be one
cent off. On 2026-12-25 these rules matched DraftKings' own payouts, to the cent
that rounding allows, in 32 finished contests, 19 of them with a tie across the
last paid place.

Later DraftKings score corrections are not republished.
