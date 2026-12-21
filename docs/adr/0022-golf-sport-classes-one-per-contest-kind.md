# Each DraftKings golf contest kind has one Sport class

ADR-0012 left the golf classes unconstrained "pending a follow-up spec with live data". The Pi's `find_new_double_ups` log for the last two PGA events is that data. It showed Showdown contests never matched and no class sorted the rest cleanly.

## Decision

| Class | Kind | Filter | Roster |
|---|---|---|---|
| `GOLF` | classic, full tournament | suffix `(PGA TOUR)` and game type 6 | six `G`, optimizer on |
| `PGAWeekend` | weekend, rounds 3-4 | suffix `(Weekend PGA TOUR)`, game type 33 | six `WG`, optimizer on (from the former `WeekendGolf`) |
| `PGAShowdown` | one round | suffix exactly `(Round [1-4])`, no game type | `("G",)`, optimizer off |

`PGAMain` and `WeekendGolf` are deleted. Neither was in the cron's `--sport` list, so no contest is stored under them. Their snapshot keys `pgamain` and `weekendgolf` go away.

## Confirmed from live data

- Classic: suffix `(PGA TOUR)`, contest type 29, game type 6.
- Showdown: the suffix is a bare `(Round N)`, which neither of the old patterns matched. **The game type is the round**: 85 is Round 2, 86 is Round 3, 87 is Round 4, and Round 1 is presumably 84 (not yet seen). The old game type 87 could only ever match Round 4.
- Birdies or Better (contest types 347, 350-352) is a different scoring format. No class claims it, and the anchored Showdown suffix keeps `(Round N Birdies or Better)` out.
- An untagged group (157966, "DP World Tour Showdown", `(Round 4)`, game type 87) is dropped by the `Featured` filter.

## Showdown has no game type check

`contest_restraint_game_type_id` holds one value, and a Showdown's changes with the round. We drop the check for `PGAShowdown` and rely on the anchored suffix `^\(Round [1-4]\)$`, rather than teach `Sport` a set of game types. The suffix alone separates every shape seen. If a non-Showdown shape ever appears with a bare `(Round N)` suffix, add a set of game types then.

## Unconfirmed: the weekend filter

`PGAWeekend`'s suffix and game type 33 did not appear in the logs. They are kept as they were. Tests check that no classic, Showdown or Birdies or Better shape matches them. Confirm them against a real weekend draft group when one first appears in the log.

## Consequences

- The **DraftKings sport** becomes a required string, `draftkings_sport`, on every sport payload, so the dashboard can drop its hard-coded golf list. The collector takes it from the sport class into a required `SourceBundle` field, and the contract rejects an empty value.
- Deploy between events (Monday to Wednesday), so the Showdown class does not start claiming contests mid-round.
- Expected after deploy: `_dubs.log` shows `[PGAShowdown] Append` for the `(Round N)` groups. `Append` is logged at DEBUG, so run `find_new_double_ups.py` with `LOG_LEVEL=DEBUG` for one run to see it.
