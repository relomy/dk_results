# Operations: the Raspberry Pi

What runs on the Pi, how often, where each job logs, and how a merged change
gets there. The design of the snapshot feed is in
[ADR-0007](adr/0007-snapshot-etl-to-cloudflare-r2.md); this page is the
runbook.

Host names, users and secrets are deliberately not in this repo. Paths below
are relative to the checkouts on the Pi; `<dk_results>` and `<read_datagolf>`
stand for the two checkout directories.

> **Maintainer to confirm:** the log locations in the table below and the deploy
> steps are not recorded anywhere in the repo. Each `TBC` marks a value that
> must be confirmed with the maintainer before this page is relied on.

## Scheduled jobs

All jobs are cron entries on the one Pi. Each runs with its own checkout's
virtualenv interpreter, `.venv/bin/python`. The Schedule column gives the
crontab minute field; the hour, day, month and weekday fields are `*`.

| Job | Checkout | Schedule | Minute field | Log |
|---|---|---|---|---|
| `snapshot_feed.py` | `<dk_results>` | every 5 min | `1-59/5` | TBC |
| `read_datagolf.py` | `<read_datagolf>` | every 20 min | `4-59/20` | TBC |
| `update_contests.py` | `<dk_results>` | every 10 min | `2-59/10` | TBC |
| `find_new_double_ups.py` | `<dk_results>` | every 10 min | `3-59/10` | TBC |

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

## Where logs go

Every entry point logs through `dk_results.logging.configure_logging`, which
writes to stderr with the format `%(asctime)s %(levelname)s [%(name)s] %(message)s`.
On the Pi the default level is `DEBUG` (set by `DK_PLATFORM=pi`), and
`LOG_LEVEL` overrides it. The cron entries must redirect that output to the
log locations in the table above; how they do so is TBC.

The discord bot writes its own file, `logs/discord_bot.log` under the checkout,
unless `DISCORD_LOG_FILE` is set.

### Live golf skip reasons (pending)

Live golf is not on `main` yet, so this section describes the intended
behaviour from relomy/dk_results#359 and must be checked against the code when
it lands. The reasons live golf was left out of a snapshot are written to the
feed's log, not to the snapshot. Intended reasons:

- DataGolf fetch failed or hit the time limit (about 5 seconds, no retries).
- Fewer than half the DraftKings golfers matched. Both event names are logged,
  and live golf is dropped for that snapshot.
- Each unmatched golfer, so that a **Name correction** can be written.

To read them, run the feed's log through a filter for the live golf logger
name, or search for the reason text, and compare the two event names in the
same run. Unmatched golfers are an ordinary log line, not a failure: the
dashboard prod check does not fail on them.

## Deploying a change to the Pi

The Pi runs code from checkouts. Merging to `main` does nothing on the Pi by
itself.

### After a dk_results merge that changes the snapshot

1. Confirm the dashboard PR that pins the new producer has been merged and
   deployed first. Otherwise the dashboard prod check can fail on unread fields.
   Deploy order is in the parent spec, relomy/dk_results#359, "Rollout and
   integration".
2. In the `<dk_results>` checkout: `git pull`, then `uv sync`. `uv sync`
   fetches `read_datagolf` at its pinned release tag.

### After a read_datagolf merge

1. In the `<read_datagolf>` checkout: `git pull`.
2. Run `uv sync` only if its lockfile changed. Its `app` group is installed by
   default, so the cron keeps its dependencies.

### Git access on the Pi

- `read_datagolf` is a public repository. No new git access is needed for it.
- `dfs-common` is a private git dependency, fetched over HTTPS by `uv sync`.
  Access is already set up on the Pi. If `uv sync` fails with a git
  authentication error, follow [`TESTING.md`](TESTING.md#dfs-common-is-a-git-dependency).

## Verifying a deploy

After the Pi pulls a change that touches the snapshot, the next
`snapshot_feed.py` run should log `feed uploaded keys=...`. During a golf
event, the uploaded golf rows should carry `live_golf`. The live smoke test is
described in relomy/dk_results#359.
