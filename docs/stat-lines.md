# Stat lines

How the snapshot job gets DraftKings stat lines (`players[].stats_text`) for
players beyond the VIP lineups. Code: `stat_lines/` and `entry_requests.py`. Only
the snapshot job does this; `db_main` asks for each VIP singly and has no extra
lineups.

## Requests in a live contest

- **VIP lineups** are asked for on every run, two entries per request (an odd one
  goes singly). The first pair goes alone.
- **Extra lineups** are the fewest non-VIP entries that cover the visible players
  at least 1% owned whom no VIP holds, at most 14 entries (7 requests). When 14
  cannot cover everyone, the most-owned players come first. They are refreshed
  about every 15 minutes, in pairs, and only for a contest with VIP lineups.
- **A failed extra request** ends that refresh; nothing is retried in the run.
  The snapshot publishes with the VIP data either way.

With 4 VIPs and 13 extras that is about 52 requests an hour per contest.

## The final read of a completed contest

A completed contest in the snapshot gets its extras read once more, so their stat
lines do not vanish when it finishes.

- It asks, in pairs, only for entries covering players who have no line read
  after their game finished.
- At most two attempts, on separate runs, and 8 requests in all: 7 pairs and one
  that failed. An attempt ends at its first failed request, and nothing is asked
  for singly instead.
- While pairs are off it waits, without using up an attempt. A run that stops at
  the 20-second limit uses none either, though its requests count toward the 8.
- It needs VIP lineups. Those come as before: single requests, saved in the
  completed-contest cache. The extras bypass that cache, which keeps whole
  responses.

Only lines read after a player's game finished are shown for a completed
contest.

## A failed pair

A pair waits 5 seconds, a single VIP request 15 and an odd extra 10. A failed VIP
pair is asked for again as singles on the same run, all at once, and nothing else
is paired for that contest in that run. The contest then stays on single
requests, with no extras:

| Failure | Singles only for |
|---|---|
| Timeout or dropped connection | 15 minutes |
| Anything else: 400 `SCO135` (DraftKings' answer to larger groups), 401, 403, 429, 5xx, bad JSON, a missing roster | 1 hour |

A hanging server therefore adds up to 5 seconds to a contest's VIP fetch, no
more than once every 15 minutes. Extra requests stop starting after 20 seconds,
shared by the run's contests. Timeouts are per connection and read, so a server
that answers very slowly can take longer.

## State

`<DFS_STATE_DIR>/stat_lines/<contest id>.json` keeps when pairs last failed, when
the extras were last tried, how much of the final read has been used, and each
player's stat line with its read time and whether the game had finished (no
usernames or entry keys). A line read before the player's game finished is
dropped after 30 minutes; one read after it is kept. Times in the future, after a
clock step, count as neither fresh nor cooling. Files untouched for 7 days are
deleted. Without a writable state directory, every lineup is a single request and
there are no extras.

## Turning the extras off

Set `STAT_LINE_EXTRAS_ENABLED=false` in `.env` (or `stat_line_extras_enabled` in
`config.json`). It takes effect on the next run and covers the final read. VIP
lineups of live contests are still asked for in pairs.

## Recording a feed run

A [`--record-dk` run](OPERATIONS.md#recording-a-feed-run---record-dk) starts with
fresh stat-line state, so every line it shows comes from a call in the recording.
It copies only the two pair-failure times, so it does not send pairs during a
cooldown, and writes nothing back. It is therefore worth up to 7 repeated
requests per contest on a run someone starts by hand. Set
`STAT_LINE_EXTRAS_ENABLED=false` to avoid them.

The replay test does not replay extra lineups yet:
`tests/feed/test_replay.py` passes no stat lines to `build_live_snapshot`, so a
recording that holds extras' lines replays without them and does not match. It
has to pass a fresh `StatLines` over a temporary directory, in the change that
commits a recording made with extras on and no cooldown. The current recording
has no extra lineups, and replaying it with stat lines fails on calls it does not
hold.

## Logs

One line per contest with VIP lineups to fetch, each run:

```text
lineup_requests contest_id=1 completed=false vip_requests=2 vip_asked=4 vip_returned=4 vip_failures=0 extra_requests=7 extra_asked=13 extra_returned=13 extra_failures=0 extras=refreshed extra_lines=13
```

`*_asked` and `*_returned` count entries, `*_requests` and `*_failures` count
requests. A completed contest's `vip_*` are 0. `extra_lines` is the number of
stat lines the extras added. `extras` is one of:

| Value | Meaning |
|---|---|
| `refreshed` | The extras were asked for on this run. |
| `not_due` | Between refreshes; the kept lines are used. |
| `done` | A completed contest with nothing more to read. |
| `disabled` | Turned off by the setting. |
| `no_vip_lineups` | No VIP lineup came back. |
| `pairs_off` | A pair failed on this run or within its cooldown, or state cannot be saved. |
| `request_failed` | A request failed; the rest were not sent. |
| `out_of_time` | The run's 20 seconds for extra requests were used up. |
| `state_unsaved` | State could not be saved, so nothing was asked. |
| `failed` | Anything else; see the `stat_lines extras failed` warning. |

A failed request also logs `lineup_request_failed contest_id=.. draft_group=..
entries=.. error=..` with the error type and HTTP status.
