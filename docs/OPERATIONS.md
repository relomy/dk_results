# Operations: the Raspberry Pi

What runs on the Pi, how often, where each job logs, and how a merged change
gets there. The design of the snapshot feed is in
[ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md); this page is the
runbook.

Host names, users and secrets are deliberately not in this repo. Paths below
are relative to the checkouts on the Pi; `<dk_results>` and `<read_datagolf>`
stand for the two checkout directories.

## Scheduled jobs

All jobs are cron entries on the one Pi. Each entry exports `DISPLAY=:0`,
changes into its checkout and runs the script with that checkout's virtualenv
interpreter, `.venv/bin/python`. The Schedule column gives the crontab minute
field; the hour, day, month and weekday fields are `*`. `<desktop>` is the
directory that holds both checkouts, and `YYYY-MM` is the current month.

| Job | Checkout | Schedule | Minute field | Log |
|---|---|---|---|---|
| `snapshot_feed.py` | `<dk_results>` | every 5 min | `1-59/5` | `<dk_results>/logs/snapshot_feed.log` |
| `read_datagolf.py` | `<read_datagolf>` | every 20 min | `4-59/20` | `<desktop>/YYYY-MM_datagolf.log` |
| `update_contests.py` | `<dk_results>` | every 10 min | `2-59/10` | `<desktop>/YYYY-MM_update_contests.log` |
| `find_new_double_ups.py` | `<dk_results>` | every 10 min | `3-59/10` | `<desktop>/YYYY-MM_dubs.log` |
| `refresh_cookies.py` | `<dk_results>` | every 20 min | `8,28,48` | `<dk_results>/logs/refresh_cookies.log` |

`db_main.py` is commented out in the crontab and does not run.

What each job does:

- **`snapshot_feed.py`** builds the multi-sport snapshot, publishes
  `latest.json` and the day manifest, and loads them into the R2 bucket. A run
  with no live contests leaves the existing pointer unchanged. See
  [ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md) and the README's
  Snapshot Feed section.
- **`read_datagolf.py`** is the sheet cron in the `read_datagolf` checkout. It
  updates the `GOLF` sheet and keeps its own dependencies.
- **`update_contests.py`** and **`find_new_double_ups.py`** are the contest
  update and new double-up jobs in dk_results.
- **`refresh_cookies.py`** exports the DraftKings cookies from Chromium with
  yt-dlp and atomically rewrites `dk_auth_cookies.pkl`. It exits non-zero and
  logs on failure. It is the only job that runs yt-dlp: every other script,
  cron or manual, only reads the pickle. A pickle older than 2 hours logs a
  WARNING and is still used. With no pickle, DraftKings calls fail with an
  error naming `refresh_cookies.py`. The feed also sends one Discord message
  per day (Eastern) when the pickle is older than 2 hours or missing, unless
  `DISCORD_NOTIFICATIONS_ENABLED` is false. Crontab line, niced so it stays out
  of the way of NBA Sheet's Chromium:

  ```cron
  8,28,48 * * * * export DISPLAY=:0 && cd <dk_results> && nice -n 19 ionice -c3 .venv/bin/python refresh_cookies.py >> logs/refresh_cookies.log 2>&1
  ```

  Minutes `8,28,48` start no other job: they miss the feed (`1-59/5`: minutes
  1, 6, 11, …), `update_contests.py` (`2-59/10`), `find_new_double_ups.py`
  (`3-59/10`) and `read_datagolf.py` (`4-59/20`), so the export (about 30 s on
  the Pi) never starts alongside them.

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

## Where logs go

Every entry point logs through `dk_results.logging.configure_logging`, which
writes to stderr with the format `%(asctime)s %(levelname)s [%(name)s] %(message)s`.
On the Pi the default level is `DEBUG` (set by `DK_PLATFORM=pi`), and
`LOG_LEVEL` overrides it. Each cron entry appends stdout and stderr to its log
in the table above (`>> <log> 2>&1`). The monthly logs start a new file each
month.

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

## Deploying a change to the Pi

The Pi runs code from checkouts. Merging to `main` does nothing on the Pi by
itself. To deploy, run `<desktop>/sync_repos.sh` on the Pi. For `dfs_common`,
then `read_datagolf`, `dk_results` and `nba_sheet`, it runs
`git pull --ff-only`, `uv sync` and `uv run pytest`, and it stops at the first
failure. A dirty working tree also stops it; `--stash` stashes the changes and
continues. `--dry-run` prints the commands without running them.

### After a dk_results merge that changes the snapshot

1. Confirm the dashboard PR that pins the new producer has been merged and
   deployed first. Otherwise the dashboard prod check can fail on unread fields.
   Deploy order is in the parent spec, relomy/dk_results#359, "Rollout and
   integration".
2. Run `sync_repos.sh`. In `dk_results`, `uv sync` fetches `read_datagolf` at
   the release tag pinned in `uv.lock`, not from the `<read_datagolf>` checkout.

### After a read_datagolf merge

Run `sync_repos.sh`. The `app` group is one of read_datagolf's default groups,
so `uv sync` keeps the cron's dependencies. A read_datagolf merge reaches
`snapshot_feed.py` only after dk_results bumps its pinned tag.

### Python version on the Pi

`requires-python` is `>=3.13.14` because 3.13.0 to 3.13.13 break frozen `slots=True`
dataclasses (a `TypeError` instead of `AttributeError` on assignment). The Pi's
system Python is 3.13.5, so `uv sync` (run by `sync_repos.sh`) skips it, downloads
uv's managed 3.13 and rebuilds `.venv` on it. Check with `.venv/bin/python --version`.
`uv` lives in `~/.local/bin`, which a non-login SSH shell does not have on `PATH`.

### Git access on the Pi

- `read_datagolf` is a public repository. No new git access is needed for it.
- `dfs-common` is a private git dependency, fetched over HTTPS by `uv sync`.
  Access is already set up on the Pi. If `uv sync` fails with a git
  authentication error, follow [`TESTING.md`](TESTING.md#dfs-common-is-a-git-dependency).

## Verifying a deploy

After the Pi pulls a change that touches the snapshot, the next
`snapshot_feed.py` run should log `feed uploaded keys=...` in its log.
