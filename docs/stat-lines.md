# Stat lines

How the snapshot job gets DraftKings stat lines (`players[].stats_text`) for
players beyond the VIP lineups. Code: `stat_lines/` and `entry_requests.py`. Only
the snapshot job's live contests do this; completed-contest fills and `db_main`
ask for each VIP singly and have no extra lineups.

## Requests

- **VIP lineups** are asked for on every run, two entries per request (an odd one
  goes singly). The first pair goes alone.
- **Extra lineups** are the fewest non-VIP entries that cover the visible players
  at least 1% owned whom no VIP holds, at most 14 entries (7 requests). When 14
  cannot cover everyone, the most-owned players come first. They are refreshed
  about every 15 minutes, in pairs, and only for a contest with VIP lineups.
- **A failed pair** is fetched again as singles on the same run, for VIPs, and
  nothing else is paired in that run. When DraftKings rejected it or left out a
  roster (it has answered 400 `SCO135` to larger groups), the contest stays on
  single requests, with no extras, for an hour before pairs are tried again. A
  timeout or dropped connection does not start that hour.
- **A failed extra request** ends that refresh; nothing is retried in the run.
  The snapshot publishes with the VIP data either way.

With 4 VIPs and 13 extras that is about 52 requests an hour per contest.

## State

`<DFS_STATE_DIR>/stat_lines/<contest id>.json` keeps when pairs last failed, when
the extras were last tried, and each player's stat line with its read time (no
usernames or entry keys). A line is dropped after 30 minutes. Files untouched for
7 days are deleted. Without a writable state directory, every lineup is a single
request and there are no extras.

## Turning the extras off

Set `STAT_LINE_EXTRAS_ENABLED=false` in `.env` (or `stat_line_extras_enabled` in
`config.json`). It takes effect on the next run. VIP lineups are still asked for
in pairs.

## Logs

One line per live contest with VIP lineups to fetch, each run:

```text
lineup_requests contest_id=1 vip_requests=2 vip_asked=4 vip_returned=4 vip_failures=0 extra_requests=7 extra_asked=13 extra_returned=13 extra_failures=0 extras=refreshed extra_lines=13
```

`*_asked` and `*_returned` count entries, `*_requests` and `*_failures` count
requests. `extra_lines` is the number of stat lines the extras added. `extras` is
one of:

| Value | Meaning |
|---|---|
| `refreshed` | The extras were asked for on this run. |
| `not_due` | Between refreshes; the kept lines are used. |
| `disabled` | Turned off by the setting. |
| `no_vip_lineups` | No VIP lineup came back. |
| `pairs_off` | A pair was rejected within the last hour, a pair failed on this run, or state cannot be saved. |
| `request_failed` | A request failed; the rest were not sent. |
| `out_of_time` | The run's 20 seconds for extra requests, shared by its contests, were used up. |
| `state_unsaved` | State could not be saved, so nothing was asked. |
| `failed` | Anything else; see the `stat_lines extras failed` warning. |

A failed request also logs `lineup_request_failed contest_id=.. draft_group=.. entries=..
error=..` with the error type and HTTP status.
