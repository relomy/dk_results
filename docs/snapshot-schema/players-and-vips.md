# Snapshot schema 3: players and VIPs

Player-pool and VIP sections split out of [`docs/SNAPSHOT_SCHEMA.md`](../SNAPSHOT_SCHEMA.md),
which holds the contract, constraints, compatibility gate, rules that apply to
every metric and the Breaking changes log. Terms are defined in `GLOSSARY.md`.

## Contest player pool: Captain ownership

| Field | Type | Meaning |
|---|---|---|
| `captain_ownership_pct` | number, optional | The share of entries that used the player as Captain, in percentage points, unrounded like `ownership_pct`. `ownership_pct` stays the total over every slot and includes it. |

It comes from the standings' `%Drafted` on the player's Captain (`CPT`) rows.
`0` means nobody captained the player: the contest has a Captain slot and the
standings carry ownership, but this player has no Captain row. It is omitted,
never null, when the contest has no Captain slot or while the standings carry no
ownership yet. A contest has a Captain slot when its salary file lists a `CPT`
row, whatever the sport is called (golf Showdown has none).

## Contest player pool: Scorecard fields

`players[]` rows gain optional fields taken from the tracked VIPs'
**Scorecards** (DraftKings' per-entry roster readout; see the glossary). A
Scorecard is fetched per entry, but these are facts about the player, identical
whichever entry holds them, so they live on the pool row the dashboard already
joins lineup rows to, not on each VIP slot. The VIPs' Scorecards are fetched each
cycle. `stats_text` alone can also come from **Extra lineups**
(see [Stat lines](../stat-lines.md)): where the VIP Scorecards give a player none,
it is the value last read from a non-VIP lineup, matched by player name. In a live
contest a value read before the player's game finished is up to 30 minutes old. A
completed contest shows only values read after it finished.

| Field | Type | Meaning |
|---|---|---|
| `rt_projection` | number, optional | The player's current real-time projected points, as DraftKings sends it (not rounded; the Google Sheet keeps a two-decimal string). `0` is a real projection and is emitted. |
| `stats_text` | string, optional | DraftKings' one-line stat summary for the player (for example "1 PaTD, 286 PaYds, 5 RuYds"). |
| `time_remaining_minutes` | number, optional | The player's **PMR** (minutes remaining). Emitted only when the Scorecard labels the unit as PMR. `0` means their game is finished and is emitted, so "done" is distinct from "unknown" (omitted). |
| `value_icon` | `fire` or `ice`, optional | DraftKings' hot / cold value marker. |

Each is omitted, never null, when DraftKings does not supply it. An empty,
missing, unparseable or unrecognised value is omitted (so a new DraftKings icon cannot fail
validation). A locked slot, a Scorecard row without an id, and a row whose id
matches no pool player get none of the fields. A pool player no tracked VIP holds
gets none but a `stats_text` from Extra lineups.
The `in_progress_player_has_stats` presence rule therefore checks only in-play
rows a tracked VIP holds and that have recorded fantasy points: a player who has not yet
scored has no stats to show (ADR-0016).

**Matching rule (classic).** A classic Scorecard lists each roster slot under its
own draftable id, while the salary file lists one id per player, so a player held
only in a secondary slot (FLEX, UTIL) never matches by id. A classic pool row
therefore takes the Scorecard facts matched by player name: the Scorecard row's
`displayName`, accent-stripped as the salary file's names are, whichever slot
holds the player. The facts matched by its own draftable id override the name
match field by field, so a player held in both a primary and a secondary slot gets
one set of facts, each field filled from either slot. A locked slot has no name and contributes nothing. A name that identifies
two people gets no fields from the name match: a name two rows of one Scorecard
share, or one the salary file lists under two draftable ids. A name no Scorecard
row carries gets no fields.

When several VIPs hold the same player, Scorecards are read in ascending VIP
entry key order and the first non-empty value per field wins, independent of
fetch order.

**Provenance of a pool row.** Name, position, roster positions, salary, team and
`game_status` come from the salary data; `ownership_pct`,
`captain_ownership_pct`, `fantasy_points` and `value` from standings;
`matchup` from draftables (matched by draftable id);
the Scorecard fields from the VIP Scorecards, matched by draftable id (Showdown)
or by player name (classic), with `stats_text` filled from Extra lineups by name; golf [`live_golf`](live-golf.md) from DataGolf,
matched by golfer name. The draftable id is a join key only and is not emitted.

**Showdown.** DraftKings lists each Showdown player twice, once priced for the
Captain slot and once for UTIL/FLEX, each with its own draftable id. A pool row
stands for the person and is priced UTIL/FLEX, so Scorecard fields match by the
UTIL/FLEX draftable id. A Scorecard that holds the player as Captain also
contributes `stats_text` and `time_remaining_minutes` (the UTIL/FLEX Scorecard's
values win). Its `rt_projection` and `value_icon` are not copied: a Captain's
points and projection are 1.5×.

Pool `fantasy_points` are base points (the person's points before the Captain
multiplier) and `value` is base points per thousand of the UTIL/FLEX salary. The
standings carry the FLEX/UTIL row's points when the player has one; for a player held
only as Captain, the base is recovered from the Captain row's points. A Captain
Scorecard's `score` is already 1.5× (finished NFL and NBA Showdown contests), and it
equals the standings Captain row (in contest 198689267 the Captain Scorecard score was 76.5 and the standings CPT row was 76.5), so the pool needs no separate Scorecard points. A
Captain-only row gets no `rt_projection`: whether a live Captain projection is
multiplied is unverified, and the dashboard hides it. VIP lineup slot
`points` come from the Scorecard and stay multiplied for a Captain slot.

## VIP lineup rows

Each `contest.vip_lineups[]` row carries the VIP's identity (`display_name`,
`entry_key`, `vip_entry_key`) and these figures, which are present for every
tracked VIP the source reports them for, including VIPs ranked below the
standings limit:

| Field | Type | Meaning |
|---|---|---|
| `rank` | integer, optional | The VIP's current contest rank. |
| `points` | number, optional | The VIP's current fantasy points. |
| `pmr` | number, optional | The VIP's minutes remaining (PMR). |

A figure that cannot be parsed is omitted, never emitted as null or a string.
Player names on every emitted row have no leading or trailing whitespace.

The rows are ordered by `rank` ascending, then `vip_entry_key`, then
`display_name` (both compared as text); a row without a `rank` or
`vip_entry_key` sorts after the rows that have one. The order is the same on
every run for the same contest state, regardless of the order in which VIP
lineups were fetched.

## VIP lineup slots

Each `contest.vip_lineups[]` row may include `players_live`, the lineup's
slots in DraftKings roster order. Every row carries `slot`, the roster
position (never empty). A revealed player also carries its existing `player_name`,
`player_key` when resolvable, optional `salary`, and `is_live` fields.

A slot takes the `player_key` of the one `players[]` row with its name, ignoring
case, surrounding whitespace and accents; `player_name` keeps its accents. With
no such row, or more than one, the slot gets a key of its own. So does an
accented name when the salary file lists two players under it without accents:
`players[]` holds only one of them. An unaccented name takes that row's key.

A player DraftKings has not revealed is represented as a locked slot:
`{slot, player_name: "LOCKED 🔒", is_locked: true}`. Locked rows omit
`player_key`, `salary`, and `is_live`; they do not identify a player, add to
swing-player VIP counts, or enter the contract's known-player key set.

## `contest.metrics.ownership_summary`

| Field | Type | Meaning |
|---|---|---|
| `source` | string | Always `vip_lineup_players`. |
| `scope` | string | Always `vip_lineup`. |
| `per_vip` | array | One row per tracked VIP entered in the contest, ordered by `vip_entry_key`. |

Each `per_vip` row:

| Field | Type | Meaning |
|---|---|---|
| `vip_entry_key` | string | The VIP's entry key. |
| `entry_key` | string, optional | The VIP's standings entry key. Absent when it could not be resolved. |
| `display_name` | string, optional | The VIP's display name. Absent when unknown. |
| `total_ownership_pct` | number | Ownership summed over every lineup slot, in percentage points, two decimals. |
| `ownership_in_play_pct` | number, optional | Ownership summed over slots whose Game status is in play (In-Progress, Delayed, Suspended), two decimals. Pre-game and finished players are excluded, so this differs from ownership remaining. |
| `is_partial` | boolean | True when the numbers may be incomplete: see below. Always present. |

Each slot's ownership and Game status come from the contest's `players[]`,
looked up by the slot's `player_key`. VIP slot rows carry neither value, so
`players[]` stays the single source of both.

`is_partial` is true when any slot is explicitly locked (`is_locked: true`),
has no matching `player_key` in `players[]` (or the matched player has no
ownership), or has an unrecognized Game status. A locked or unmatched slot
adds nothing to either sum. An unrecognized status still counts toward
`total_ownership_pct` but not toward `ownership_in_play_pct`. Unknown status
sets `is_partial` for golf-like pools too, even though golf omits
`ownership_in_play_pct`.

Omitted when:

- no tracked VIP is entered (`vip_lineups` is empty), or no entered VIP has
  an entry key and lineup slots. The whole metric is absent, not an empty `per_vip`.

Omitted per row when:

- the sport has no Game status (golf): `ownership_in_play_pct` is absent and
  `total_ownership_pct` is still emitted.

The pre-v3 `ownership_in_play_source` field is not emitted. **Behavior change
from pre-v3:** the old producer counted pre-game players as in play; they are
now excluded.

