# Upcoming contests

`upcoming_contests` is a top-level object keyed by lowercase sport name, as
`sports` is. Each entry is the sport's contest that has no live data yet. It is
omitted when no sport has one. Why it sits outside `sports` is in
[ADR-0024](../adr/0024-upcoming-contests-beside-sports.md).

- **Which contest.** The one the "starting soon" alert picks. A contest that
  started less than 3 hours ago and has no live data yet comes first, so it
  stays from before its start until it appears under `sports`. Compare
  `start_time` with the current time to tell the two apart.
- **A sport may be in both** `sports` (a live or recently completed contest)
  and `upcoming_contests`. `contest_id` differs between them.
- **`sports` may be empty**, when `upcoming_contests` is all there is to
  publish.
- **VIPs.** `vips` are the names saved by the last VIP scan, and
  `vips_checked_at` is when it read them. No `vips_checked_at` means the
  entrant list has not been read (contests locking on a later day are not yet
  scanned), so an empty `vips` then says nothing. `vips_complete` is false when
  more VIPs may be entered.

The Discord alerts link to `live/<sport>?contest=<contest_id>`.
