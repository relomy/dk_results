# Operations: the Raspberry Pi

What the dk_results jobs on the Pi do and what they log. The design of the
snapshot feed is in [ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md).

Job schedules, cron log paths, deploying a change and rebuilding the Pi are in
the private repo `relomy/dfs_ops`, `docs/OPERATIONS.md`.

## Scheduled jobs

The jobs are cron entries on the one Pi. What each one does:

- **`snapshot_feed.py`** builds the multi-sport snapshot, publishes
  `latest.json` and the day manifest, and loads them into the R2 bucket. A run
  with no live contests leaves the existing pointer unchanged. A run that
  uploads logs `feed uploaded keys=...`. See
  [ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md) and the README's
  Snapshot Feed section.
- **`update_contests.py`** and **`find_new_double_ups.py`** are the contest
  update and new double-up jobs in dk_results.
- **`refresh_cookies.py`** exports the DraftKings cookies from Chromium with
  yt-dlp and atomically rewrites `dk_auth_cookies.pkl`. It exits non-zero and
  logs on failure. It is the only job that runs yt-dlp: every other script,
  cron or manual, only reads the pickle. A pickle older than 2 hours logs a
  WARNING and is still used. With no pickle, DraftKings calls fail with an
  error naming `refresh_cookies.py`. The feed also sends one Discord message
  per day (Eastern) when the pickle is older than 2 hours or missing, unless
  `DISCORD_NOTIFICATIONS_ENABLED` is false.

  **A fresh machine, or a dev machine, has no pickle.** Run
  `.venv/bin/python refresh_cookies.py` once in the checkout before any other
  script that talks to DraftKings.

### Recording a feed run (`--record-dk`)

`snapshot_feed.py --record-dk DIR` runs the feed as the cron does, and also
records it into `DIR`: every DraftKings call with its answer, the run's clock,
VIP list and `contests` rows, and the payload it built. Nothing else about the
run changes: it still writes the sheets, sends Discord messages and uploads to
R2. Only the DraftKings client is wrapped. Without the flag the feed is
unchanged. `DIR` is created if needed, and a recording already there is
replaced. A run with no live contests writes nothing. The log line
`recorded feed run dir=<DIR> calls=<n>` confirms it.

The recording is scrubbed of cookies, auth headers and webhook URLs. It is the
input of the replay test; how to record on the Pi without overlapping the cron
run, and how to commit the result, is in
[TESTING.md](TESTING.md#recording-a-feed-run).

### Completed-contest cache

A completed-contest fill's DraftKings responses are saved once in
`<DFS_STATE_DIR>/completed_contests/<dk_id>.json` and served on later runs until
the completion window closes (ADR-0015). Each run logs one line per fill:

```text
completed_cache dk_id=<id> served=<n> fetched=<n> saved=<True|False>
```

`served` calls came from the cache and `fetched` calls went to DraftKings. The
first run shows `served=0` and `saved=True`; later runs show `fetched=0` and
`saved=False`. The `salary_download` line from `contest_fetch` is logged either
way, so it does not mean DraftKings was called.

## Logging

On the Pi the default log level is `INFO` (the same as elsewhere), and
`LOG_LEVEL=DEBUG` or `--verbose` raises it for one run. The discord bot uses the
same setup, so its `logs/discord_bot.log` records INFO unless the bot is
started with `LOG_LEVEL=DEBUG`.

The discord bot writes its own file, `logs/discord_bot.log` under the checkout,
unless `DISCORD_LOG_FILE` is set.

## Live golf skip reasons

A golf snapshot still publishes when [Live golf](snapshot-schema/live-golf.md)
is missing, and it carries no `presence_warnings` for it. The reason is only in
`snapshot_feed.log`, from the logger `dk_results.services.snapshot_v3.live_golf`.

| Log message | Level | What was left out, and why |
|---|---|---|
| `live golf omitted: time limit (<error>)` | WARNING | Every golfer: DataGolf did not connect or answer within 5 seconds. |
| `live golf omitted: HTTP failure (<error>)` | WARNING | Every golfer: the request failed, such as a connection error or a 4xx or 5xx status. |
| `live golf omitted: parse failure (<error>)` | WARNING | Every golfer: the response was not the expected payload. If it repeats, DataGolf has changed shape. |
| `live golf omitted: match rate below 50% (<matched> of <total> golfers, <rate>%; DraftKings event=<name>; DataGolf event=<name>)` | WARNING | Every golfer of that golf sport payload: under half of its pool matched, so DataGolf is taken to be serving a different tournament. Compare the two event names; if they are the same tournament, the names stopped matching. |
| `live golf omitted for golfer=<name>: no DataGolf match` | INFO | That golfer: no exact, Name correction or fuzzy match. `<name>` is the DraftKings name. To add a Name correction, add it in `read_datagolf`, release a tag and bump the pin here. |

A fetch failure is logged once per snapshot build, with its traceback. A low
match rate is logged once per golf sport payload, and that payload's unmatched
golfers are then not logged one by one. Otherwise each unmatched golfer is
logged once per golf sport payload.
