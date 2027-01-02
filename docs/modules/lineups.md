# VIP lineups and stat lines

Part of the [module map](../MODULES.md).

## `vip_lineups.py`

`fetch_vip_lineups(...)` gathers VIP entries and parses Scorecards into
`VipLineup`/`VipPlayer` values. The `DkHttpPort` protocol makes the DraftKings
fetch injectable; `load_vips()` and `build_vip_entries()` complete the module's
interface, with `stats_text_by_name` and `stats_text_of` for stat lines.

## `entry_requests.py`

`EntryRequests` asks DraftKings for one contest's lineups, singly or in pairs,
counts and logs the requests, and answers each entry in the single-entry shape.
After a failed pair it asks singly and reports the failure to its caller. Its
`EntryPort` protocol is the part of the DraftKings client it needs.

## `stat_lines/`

Which lineups the snapshot job asks for on a run, and the stat lines it keeps
between runs ([behaviour](../stat-lines.md)). `StatLines.contest(...)` returns a
`LineupRun`: `vip_requests` for the VIP fetch, then `extra_stats(...)`.
`contest_fetch` uses `NoLineupRun` where there are no stat lines.
`completed_fills` switches to the one read of a completed contest, and
`for_recording` builds the state a `--record-dk` run starts from. `cover.py`
picks the entries; `state.py` owns the saved file.
