# NFLShowdown tracks every game that overlaps no other

ADR-0017's start windows stood in for the real goal: track every NFL Showdown that doesn't overlap another one. They missed two of the three Christmas Day 2026 games, so overlap now replaces them (issue #460).

## Decision

For `NFLShowdown` only:

1. Two Showdowns overlap when their starts are less than **3 hours 15 minutes** apart, the assumed length of a game. A game that overlaps no other is tracked at any time of day.
2. `Featured` is not required. Game type 96 and the suffix patterns are, and only games passing both count towards overlap.
3. Overlapping games are skipped, except among games starting at or after 18:00 ET that overlap each other: the earliest Featured one is kept. Two Featured at the same earliest minute, or none Featured, keeps none.
4. Double ups of $25-$50 with at least 125 entries are added as before. A tracked game with none gets only its largest one with at least 50 entries, and only while its draft group has no stored `NFLShowdown` contest.

`Sport.min_start_gap` turns on rules 1-3 and `Sport.dub_fallback_min_entries` rule 4.

## Evidence

Lobby pull on 2026-12-25. "Largest" is the largest $25-$50 single-entry double up.

| Start (ET) | Game | Featured | Largest | Start windows | Now |
|---|---|---|---|---|---|
| Fri 13:00 | GB @ CHI | no | 91 | skipped | tracked |
| Fri 16:30 | BUF @ DEN | no | 137 | skipped | tracked |
| Fri 20:15 | LAR @ SEA | yes | 137 | tracked | tracked |
| Sat 16:30 | CIN @ IND | no | 137 | skipped | tracked |
| Sat 20:00 | WAS @ MIN | yes | 137 | tracked | tracked |
| Sun 13:00 | six games, one Featured | mixed | 16-22 | skipped | skipped |
| Sun 16:05 | TEN @ LV | no | 16 | skipped | skipped |
| Sun 16:25 | SF @ KC | yes | 22 | skipped | skipped |
| Sun 20:20 | JAX @ DAL | yes | 229 | tracked | tracked |
| Mon 20:15 | NYG @ DET | yes | 367 | tracked | tracked |

ADR-0017 rejected this approach "for now" because it needs an assumed game length. 3:15 separates the pairs seen so far: 13:00 and 16:30, or 16:25 and 20:20, don't overlap; 13:00 and 16:05 do.

## Started games

A started game leaves the upcoming lobby, so at 16:06 on a Sunday the 16:25 game would look free of overlap. Each run therefore also reads the live lobby (`getlivecontests`, anonymous, ADR-0009), after the upcoming one so that a game starting in between is not missed.

- **Stored rows alone** were rejected: a game that was skipped (TEN @ LV) has no row, and it is exactly the one that matters.
- **Saving every decision in a new table** was rejected as more state than the problem needs.

The live lobby is a list of contests with no draft groups. Each contest gives its draft group, game type and start; the suffix is the last parenthesised part of its name. Nothing there gives the `Featured` tag, nor does DraftKings' draft group endpoint. The tag matters in one case: a Featured night game still upcoming when a night game it overlaps has started. Stored rows decide it, since only a tracked game has one: the upcoming game is skipped only when the started game's draft group has a stored `NFLShowdown` contest and its own does not. If neither or both are stored, it is kept.

## Consequences

- Rule 3 compares each game only with the games it overlaps itself, not with a chain of them: of three night games 2 hours apart with the first and last Featured, both are kept, since they don't overlap each other.
- A night game that overlaps a game starting before 18:00 is skipped, Featured or not. No NFL schedule seen so far has such a pair.
- If the live lobby read fails, the run fails, as it already does when the upcoming read fails. The next run retries.
- `dkcontests --sport-class NFLShowdown` calls the same `select_draft_groups` as the scheduled job, with the sport's stored rows, so it lists the games production tracks. It keeps its own date, fee and confirmation choices, prints each skipped game with its reason, and `--draft-group` adds a skipped one to the list, where the usual choice by date, fee and entries still applies.
- If the earlier of two overlapping Featured night games never had a qualifying contest stored, the later one is skipped before the earlier starts and tracked after. Accepted: nothing records that the earlier one was Featured, and it has no contest to compete with.
- A started game counts only while DraftKings lists it as live. One that finished and left within 3:15 of its start would stop counting.
- A contest can stay live for about 4¼ hours after its start, so back-to-back games can briefly both be live; `get_live_contest` then picks by fee, entries, then later start (#225). Accepted for now.
- `Sport.start_windows` stays available, but no sport sets it.
