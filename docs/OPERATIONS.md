# Operations: the Raspberry Pi

What the dk_results jobs on the Pi do and what they log. The design of the
snapshot feed is in [ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md).

Job schedules, cron log paths, deploying a change and rebuilding the Pi are in
the private repo `relomy/dfs_ops`, `docs/OPERATIONS.md`.

## Scheduled jobs

The jobs are cron entries on the one Pi. What each one does:

- **`snapshot_feed.py`** builds the multi-sport snapshot, publishes
  `latest.json` and the day manifest, and loads them into the R2 bucket. A run
  with no live, recently completed or upcoming contest leaves the existing
  pointer unchanged, as can one that could read no contest it tried. One that
  keeps published live data logs `keeping the last published snapshot`
  ([ADR-0024](adr/0024-upcoming-contests-beside-sports.md)). A run that
  uploads logs `feed uploaded keys=...`. See
  [ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md) and the README's
  Snapshot Feed section.
- **`update_contests.py`** and **`find_new_double_ups.py`** are the contest
  update and new double-up jobs in dk_results.
  Each touches a file under the checkout when a run works
  ([success markers](#success-markers)).
- **`weekly_recap.py`** posts the group's week awards to
  `DISCORD_RECAP_WEBHOOK` once per week, and needs `recap_group.yaml` in the
  checkout. It calls no DraftKings. See the README's Weekly Recap section.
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

### Success markers

A file's modification time is when that job last worked; nothing reads its
content. A run with nothing to do counts.

- `logs/update_contests.last-success`: `update_contests.py` listed the
  incomplete contests and, if it tried any, at least one synced. Not touched
  with no DraftKings client, after an error that ended the run, when every
  contest tried failed, or when every state write failed. It says nothing about Discord: failed warnings,
  results messages and VIP scans still count as success.
- `logs/find_new_double_ups.last-success`: `find_new_double_ups.py` got through
  every sport it was asked for. A sport whose lobby read fails is logged and
  skipped, and the run exits 1. Any other error ends the run, a failed Discord
  send included.

A run skipped by the crontab's lock touches nothing. A marker that cannot be
written logs `could not write the success marker` and changes nothing else.

### Recording a feed run (`--record-dk`)

`snapshot_feed.py --record-dk DIR` runs the feed as the cron does, and also
records it into `DIR`: every DraftKings call with its answer, the run's clock,
VIP list and `contests` rows, and the payload it built. Nothing else about the
run changes: it still writes the sheets, sends Discord messages and uploads to
R2. Only the DraftKings client is wrapped. Without the flag the feed is
unchanged. `DIR` is created if needed, and a recording already there is
replaced. A run that publishes nothing writes nothing. The log line
`recorded feed run dir=<DIR> calls=<n>` confirms it. Extra lineups are asked for
again on such a run ([Stat lines](stat-lines.md#recording-a-feed-run)).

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

### Contest replays

`contest_replay.py` publishes `results/replay/<contest_id>.json`
([format](snapshot-schema/replay.md)) for each contest completed in the last 30
days that has none. It is not part of the snapshot feed and changes nothing the
feed publishes. It reads the stored snapshots, `results/recent.json` and the
contest database and needs the same R2 environment as the feed. A contest is
done when its file exists; to rebuild one, delete its object. It needs
`DFS_STATE_DIR` for the [list of replays](#list-of-replays): without it the
replays are still published, and the run exits 1.

```bash
.venv/bin/python contest_replay.py --dry-run
.venv/bin/python contest_replay.py
```

`--dry-run` builds every missing replay and reports it without uploading. A real
run builds at most 5, newest first (`--limit` changes it), from at most 20
tries, so a backfill takes several runs. One snapshot is held at a time.

A contest is built once it is over: an hour after `completed_at` when
`results/recent.json` lists it, two days after when it doesn't, and five days after
its last snapshot when nothing says it completed. To find contests it reads
every 24th snapshot and the ends of each sport's unbroken stretches, so a run
downloads a few hundred snapshots even with nothing to publish: run it about
daily, not every few minutes. A contest the feed followed for under two hours in
the middle of a longer stretch can fall between samples and get no replay.

A contest whose final snapshot is still missing waits until 18 hours after
`completed_at`, while the completed-contest fill can still publish it.

A contest with fewer than 12 stored snapshots (about an hour of them, counted
before thinning) gets no replay, so the dashboard shows no link. The summary
counts it in `too_short`, not as a failure, and it takes nothing from `--limit`
or from the tries. It is read again each run until its snapshots expire.

Each replay logs one line, then a summary:

```text
contest_replay contest_id=<id> sport=<sport> ends_final=<True|False> steps=<n> snapshots=<n> bytes=<n> unfinished_pct=<n> start_delay_min=<n> last_step_at=<time> completed_at=<time>
contest_replay done dry_run=<bool> found=<n> already_published=<n> waiting=<n> built=<n> not_final=<n> failed=<n> failed_ids=<ids> unread_samples=<n> start_expired=<n> too_short=<n> bytes=<n> seconds=<n> list_failed=<bool>
```

`start_delay_min` is the minutes from the contest's `start_time` to the first
step: a large number means the feed picked the contest up late.

`unfinished_pct` is the share of players not final at the last step, the slate a
replay with `ends_final=False` misses; it is `None` where players carry no game
status (golf). A contest any snapshot of which cannot be read publishes nothing,
is listed in `failed_ids`, and is tried again next run; the command then exits 1.
A sampled snapshot that cannot be read is counted in `unread_samples` (it could
hide a contest) and the command exits 1. A manifest or `results/recent.json`
that cannot be read stops the whole run.

The bucket deletes old snapshots while the manifests still list them. Those are
skipped without an error, and a contest whose `start_time` is before the oldest
stored snapshot gets no replay, since its start is gone; `start_expired` counts
them.

### Live replays

`live_replay.py` publishes `results/live-replay/<contest_id>.json`
([format](snapshot-schema/replay.md)) for the contests the snapshots show. Run it
just after each snapshot. It is not part of the snapshot feed, never writes to
`results/replay/`, and needs `DFS_STATE_DIR` and the feed's R2 environment. It
does not read the contest database.

```bash
.venv/bin/python live_replay.py --dry-run
.venv/bin/python live_replay.py
```

`--dry-run` uploads nothing and leaves the state untouched.

A normal run reads the day's manifest and the snapshots added since the last run
(usually one), and uploads one file per contest that gained a step. After
midnight UTC it reads yesterday's manifest too, once. A contest that has
completed also has its finished replay looked up, at most hourly; one the feed
left, every six hours.

State is in `<DFS_STATE_DIR>/live_replay/`: `index.json`, a `lock` file and one
`<contest_id>.jsonl` per contest with a line per snapshot. A contest's file is
removed once its finished replay exists, or 14 days after it was last seen.
Deleting the directory is safe: the contests in the newest snapshot are rebuilt
from the stored ones.

A contest whose state is missing, damaged or behind is rebuilt from the
snapshots since its start, at most 24 a run, and published only once caught up:
about 30 minutes for a full NFL Sunday and over 3 hours for a four-day golf
contest, at one run per 5 minutes. A run that falls behind by more than 24
snapshots publishes nothing until it has caught up, and neither does one where a
snapshot failed to read.

Only one run works at a time; a second one logs `skipped` and exits 0. The exit
code is 1 when the manifest, a snapshot or an upload failed, or a contest's
history file held nothing readable and was deleted. A snapshot that cannot be
read is retried, and passed over after 3 runs, for every contest at once. A
snapshot one contest cannot use puts only that contest behind.

```text
live_replay done dry_run=<bool> read=<n> published=<n> published_ids=<ids> backfilling=<ids> failed=<n> seconds=<n> list_failed=<bool>
```

`read` counts snapshots and `backfilling` names the contests not yet caught up.

Results messages (soft-finished, updated and ended) link the dashboard's replay,
so a contest without a GIF can still be watched. `update_contests.py` adds the
link when `DASHBOARD_BASE_URL` is set and `<DFS_STATE_DIR>/live_replay/index.json`
says the live replay is uploaded or the finished one exists, so both jobs need
the same `DFS_STATE_DIR`. It reads nothing from R2 for this.

### List of replays

Both replay jobs keep `results/replays.json`
([format](snapshot-schema/replay.md#resultsreplaysjson)). They take turns through
the lock `<DFS_STATE_DIR>/replay_list.lock`, so both need the same
`DFS_STATE_DIR` on the same host.

A failed update never stops or undoes a replay upload: the job logs it, ends
with `list_failed=True` and exits 1. A new item is first saved in
`<DFS_STATE_DIR>/replay_list_pending.json`, and the next run of either job that
can update the list takes it and removes the file. The finished job also offers
every in-window file it finds.

A live run with nothing newly over and nothing pending does not touch the list. A
finished run reads it once and writes it only if it changes.

Either job that finds the list missing or damaged rebuilds it from the stored
replay files, which means reading every one; live runs are skipped while the live job
does that. A file it has to leave out as unusable is named in the log and the run
exits 1. To rebuild by hand, for instance for replays published before the list
existed, or after deleting a replay file:

```bash
.venv/bin/python contest_replay.py --rebuild-list --dry-run
.venv/bin/python contest_replay.py --rebuild-list
```

It logs `contest_replay rebuild done dry_run=<bool> listed=<n> bad=<n> bad_keys=<keys>`
and exits 1 when a file was left out as unusable (`bad`) or when a file or
listing could not be read, which leaves the list as it was.

### Replay GIFs

`replay_gif.py` posts a GIF of a contest's replay to the Discord channel as its
own message, once. Run it every few minutes. It is off unless
`REPLAY_GIF_ENABLED` and `DISCORD_NOTIFICATIONS_ENABLED` are on.

```bash
.venv/bin/python replay_gif.py --dry-run
.venv/bin/python replay_gif.py --dry-run --contest-id <id>
.venv/bin/python replay_gif.py
```

It needs `DFS_STATE_DIR`, the feed's R2 environment (it only reads),
`DISCORD_BOT_TOKEN`, `DISCORD_CHANNEL_ID`, `REPLAY_GIF_DIR` (the directory of
dk_dashboard's `replay-gif.mjs`) and, when `node` is not on cron's `PATH`,
`REPLAY_GIF_NODE`. `DASHBOARD_BASE_URL` adds the replay link.

A contest is due when its first results message (soft-finish) went out after
posting was switched on, and its GIF is drawn once its live replay file has
`ends_final` true and at least one VIP finished in the cash: on or above the
cash line at the last step, whatever that paid. Otherwise it is skipped for good
before anything is drawn, with `replay_gif skipped contest_id=<id>; <why>`, also
when the cash line or every VIP's score is unknown there. GIFs are made one at a time, oldest results first, at
`nice` 19, each within 120 seconds. One run holds the lock
`<DFS_STATE_DIR>/replay_gif/lock`; a second one logs `skipped` and exits 0.

A contest is tried at most 3 times (drawing the GIF, or a send Discord refused)
and not at all 6 hours after its results message. Giving up logs one WARNING,
`replay_gif gave up contest_id=<id> reason=<why>`. A send that may have arrived
(timeout, lost connection, 3xx, 5xx, or a run that died during it) is never
repeated, so a GIF can be missing but is not posted twice. A replay the command
finds nothing to draw in (exit 3) also logs `skipped`. A missing command or setting
is an ERROR every run and uses up no tries.

State is in `<DFS_STATE_DIR>/replay_gif/state.json`. A run with posting off
deletes it, so switching on again after such a run posts nothing older; deleting
it by hand does the same. Removing or pausing the cron entry instead keeps it:
when the job runs again, contests whose results message went out since posting
was switched on and under 6 hours ago are posted, and older ones from the last 7
days are logged as given up. `--dry-run` draws the GIFs and logs `would post` with the size and
message, posting and saving nothing, also with posting off. With
`--contest-id` it takes that contest however old.

The exit code is 1 when a GIF failed or the run could not start.

## Stat lines

The snapshot job's lineup requests, their log lines and the off switch:
[Stat lines](stat-lines.md).

## VIP scan

`update_contests.py` reads the entrant list of each contest locking today (Eastern) before it
sends warnings, with the logged-in session and `vips.yaml`. It takes each draft group's contests
in selection order and stops at the first with a VIP. Those the alerts can pick (up to the sport's
first with a VIP) are read before the rest, which only `!upcoming` lists. A contest is read about
hourly, then on every run in its last hour. A list over 10 pages (about 1,000 entries) with no VIP
found is read every 2 hours, then every 20 minutes. A read stops at 50 pages of 99 names. One run reads for at most
3 minutes and gives up after 3 failed reads in a row (`vip_scan stopped early`); the contests left
over go first next run. Names not reread for 75 minutes are announced as "at least". It runs only when
`DISCORD_NOTIFICATIONS_ENABLED` is on. Each read logs one line:

```
vip_scan sport=NBA dk_id=123 found=2 complete=True pages=4
```

`complete=False` means a page failed, the page cap was hit or the list was empty.

The same run then marks each sport's upcoming pick in `contests.vip_followed` while it has a saved
VIP, and logs `vip_follow sport=NBA dk_id=123` when a mark changes (`dk_id=None` clears it). The
mark stays once the contest starts, and the sheet, feed and alerts follow that contest until it is
marked completed, so one stuck unfinished keeps its sport until it is closed.

## Logging

On the Pi the default log level is `INFO` (the same as elsewhere), and
`LOG_LEVEL=DEBUG` or `--verbose` raises it for one run. The discord bot uses the
same setup, so its `logs/discord_bot.log` records INFO unless the bot is
started with `LOG_LEVEL=DEBUG`.

The discord bot writes its own file, `logs/discord_bot.log` under the checkout,
unless `DISCORD_LOG_FILE` is set.

### Log rotation

An hourly cron entry runs `logrotate` as the checkout's user. The size limit and
the number of archives kept are in its config.

| Log | Rotated? |
|---|---|
| `logs/snapshot_feed.log`, `logs/refresh_cookies.log` | Yes. Each cron run reopens its log with `>>`, so the run after a rotation writes to the new file. |
| `logs/discord_bot.log` | **No.** The bot holds the file open and would keep writing to the renamed file. The config names its files one by one; don't replace them with `*.log`. |
| `~/Desktop/YYYY-MM_dubs.log`, `~/Desktop/YYYY-MM_update_contests.log` | No. Each month starts a new file. |

The config is `~/.dk-results-logrotate.conf`, and its text is in `relomy/dfs_ops`,
`docs/REBUILD.md`, "Log rotation". The cron line is in that repo's `crontab`. On a
new card, follow `docs/REBUILD.md` from the start. To reinstall on a running Pi:

1. Write the config from the "Log rotation" step.
2. If `crontab -l` lacks the line, run `crontab -e` as the checkout's user and
   copy it from the repo's `crontab` to the same place in the file.
3. Run dfs_ops' `scripts/install-crontab.sh`. If it says the live crontab was
   edited, the line is not exactly as in the repo, or something else differs:
   the diff it prints shows where. Fix that and run it again.

To check it, run these in the dk_results checkout on the Pi. They change nothing:

```bash
crontab -l | grep logrotate
cat ~/.dk-results-logrotate.conf
/usr/sbin/logrotate -d --state ~/.dk-results-logrotate.status ~/.dk-results-logrotate.conf
ls -l logs/
```

The dry run (`-d`) must consider only the two rotated logs. After a rotation, the
old log is `<name>.log.1` and the job's next run writes to a new `<name>.log`.
`.1` stays uncompressed until that log's next rotation, which makes it `.2.gz`.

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
