# Presence rules are strict before merge and recorded, not blocking, at runtime

A snapshot field can be blank where a value belongs: no payout on a cashing row, no stats for a live player. Until now someone found it, if at all, by looking at the dashboard. The producer therefore gains **presence rules**: expectations that a field is filled in a given game state. The first three are a cashing standings row has `payout_cents`, an unlocked VIP slot has `player_key`, and an in-progress player has `stats_text` and `rt_projection`.

## Context

The hand-written validator blocks publishing on any violation. Some blanks come from DraftKings, not from producer code, and a build blocked mid-slate freezes the dashboard on a stale snapshot.

## Decision

Presence rules are strict before merge and recorded, not blocking, at runtime.

- In CI, the goldens test fails when any golden carries a presence warning, so a code bug that leaves a field blank is caught before merge.
- At runtime, a broken rule never stops a snapshot from publishing. It is recorded in the snapshot's required top-level `presence_warnings` list as a `{path, rule}` object each; the list is empty when nothing failed.
- Shape and type checks are unchanged: the pydantic contract and the hand-written validator still raise and block publishing. The build runs them first, then the presence rules.
- The rules live with the hand-written validator as a separate group that returns warnings, not violations.

## Considered options

- **Block at runtime.** One blank cell would stop the feed during a live slate.
- **Log only.** Consumers cannot see a log; the warning has to travel with the artifact.
- **Conditional rules in the dashboard.** They are truths about the data, which the producer owns under ADR-0014.

## Consequences

- Each rule needs a scenario covering its state, so the strict goldens test exercises it.
- A real-data blank surfaces through the dashboard's prod check and becomes a new scenario.
- A rule that holds for scenarios but not for real data (for example an in-progress player no tracked VIP holds carries no Scorecard facts) shows up as warnings in production rather than as a blocked build.
- `presence_warnings` is a new required field, so a consumer that allowlists top-level keys must add it.

## Addendum 2026-12-13: `in_progress_player_has_stats` is scoped to VIP-held rows

The consequence above happened (#421): during a live Showdown, every in-play pool row no tracked VIP held warned, about 90 warnings per snapshot, which failed the dashboard's Prod Check. Scorecard facts exist only for VIP-held players, so the rule asked for data the producer cannot have. The rule now applies only to in-play rows whose `player_key` sits on an unlocked slot of a tracked VIP's `vip_lineups[].players_live[]` in the sport. It reads the snapshot itself, so no field is added. A row held only as a Showdown Captain is expected to have `stats_text` alone, because a Captain's `rt_projection` is not copied to the pool row. A blank on a held row still warns, and means DraftKings sent no value. Filling stats for unheld players was rejected: no source for them is known.

## Addendum 2027-01-01: the hand-written validator is gone

Its blocking rules moved onto the pydantic contract models (#516), so the contract is the one blocking check. The presence rules, in `presence_rules.py`, are unchanged.

## Addendum 2027-01-02: Extra lineups are a source for unheld players' stats

The 2026-12-13 addendum rejected filling stats for unheld players because no source was known. **Extra lineups** are one: non-VIP entries' Scorecards, read for `stats_text` alone ([Stat lines](../stat-lines.md)). The presence rule stays limited to VIP-held players, because Extra lineups cover only some players and can be turned off.
