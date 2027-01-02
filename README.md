# dk_results

Operational tooling for DraftKings contest tracking, Google Sheets updates, and Discord
notifications (see `db_main.py:main`, `completion_processor/processor.py:CompletionProcessor`,
`find_new_double_ups.py:main`, `bot/discord_bot.py:main`).

## Tooling

- Setup: `uv sync`
- Tests: `uv run pytest`
- Quality (format check, lint, types, complexity): `scripts/check-quality.sh`
- Apply formatting fixes: `uv run --group quality ruff format .`

## Shared Infrastructure

- Google Sheets + Discord primitives are provided by `dfs_common`.
- `dfs-common` is installed as a git dependency pinned to a release tag (see
  `pyproject.toml:[tool.uv.sources]` and `docs/TESTING.md`); no sibling
  checkout is required.

The optimizer solves with HiGHS through PuLP 4 (`pulp[highs]`, backed by the
`highspy` wheel), so no native solver install is needed on any platform. Verify
optimization with a real solve:

```bash
uv run pytest tests/analytics
```

## Sheet Service

Construct the sheet service with the repo helper so entry points only need one import:

```python
from dk_results.sheets.sheets_service import build_dfs_sheet_service

sheet = build_dfs_sheet_service("NBA")
```

## Runtime Entry Points (Externally Scheduled)

Scheduling is external to this repo (cron/systemd/etc). Each entry point exposes a
`main()` and is runnable as a script or module (`db_main.py:main`,
`find_new_double_ups.py:main`, `update_contests.py:main`, `bot/discord_bot.py:main`,
`snapshot_feed.py:main`).

## Snapshot Feed (dashboard publish)

`snapshot_feed.py` is the committed, scheduled replacement for the hand-run
`export_fixture … && export_fixture publish && wrangler r2 object put …` recipe.
It builds a multi-sport snapshot, derives the latest pointer and UTC-day
manifest, and loads `snapshots/*`, `manifest/*`, and `latest.json` into the
dashboard's object store (Cloudflare R2 bucket `dk-dashboard-data`). Design and
rationale: `docs/adr/0007-snapshot-etl-to-cloudflare-r2.md`.

```bash
uv run python snapshot_feed.py
```

Sports default to every supported sport; the database decides which have live
contests, and a failure in one sport degrades that sport only. Configuration
comes from the environment — the bucket name from `R2_BUCKET`, credentials and
endpoint from `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`. No
secret is committed. Each snapshot is stamped with its producer commit: set
`DK_RESULTS_COMMIT` to a full SHA on a deploy without git metadata, otherwise it
is read from the checkout (`null` when the checkout has uncommitted changes).

Behavior notes:
- Uploads are ordered `snapshots/<name>.json` → `manifest/<date>.json` →
  `latest.json` (last), so the latest pointer never names an absent snapshot; a
  failed upload leaves the previous `latest.json` intact.
- The producer keeps no local state: it stages into an ephemeral temp directory
  and reads/appends/writes the day manifest through the object store each cycle.
- A run with no live, recently completed or upcoming contest skips the load and
  leaves the existing pointer unchanged, as does one that would replace
  published live data it could not refresh (ADR-0024).
- Snapshot keys are immutable and timestamped; a 30-day R2 lifecycle rule on
  `snapshots/` and `manifest/` ages old objects out (a bucket-side setting,
  provisioned out of band — not code here).

## Weekly Recap

`weekly_recap.py` posts one Discord message of awards for a group of friends,
covering a Tuesday to Monday week of completed double-ups.

```bash
uv run python weekly_recap.py --dry-run                   # print it, send nothing
uv run python weekly_recap.py                             # send the last finished week
uv run python weekly_recap.py --week-ending 2026-12-28    # a Monday that has passed
```

- The week is the most recent one whose Monday is over in New York. A contest
  belongs to the day it started.
- It makes no DraftKings request. It reads `contests.db` and the saved standings
  files, and leaves out a contest whose file is missing or was saved before the
  contest ended.
- The group is `recap_group.yaml` (copy `recap_group.yaml.sample`), apart from
  the VIP list. With no file, or no entry from the group that week, it sends
  nothing.
- It posts only to `DISCORD_RECAP_WEBHOOK`, never to another webhook, and
  `DISCORD_NOTIFICATIONS_ENABLED=off` silences it.
- A week is sent once: it is recorded after Discord accepts it. A failed send
  exits non-zero and can be run again.

## Export Fixture Snapshot

Use the unified CLI to export a deterministic, decision-ready JSON snapshot for one contest:

```bash
uv run python export_fixture.py --sport NBA --out fixtures/nba-primary-live-fixture.json
```

Optional explicit contest:

```bash
uv run python export_fixture.py --sport NBA --contest-id 123456789 --out fixtures/nba-123456789-fixture.json
```

Multi-sport bundle for testing with explicit IDs:

```bash
uv run python export_fixture.py bundle --item NBA:188080404 --item GOLF:187937165 --out /tmp/dk-two-sport-bundle.json
```

Publish helper for dashboard `latest.json` + UTC-day manifest entry from an existing snapshot:

```bash
uv run python export_fixture.py publish \
  --snapshot /tmp/dk-two-sport-bundle.json \
  --root /tmp/dashboard-data
```

This writes:
- `/tmp/dashboard-data/latest.json`
- `/tmp/dashboard-data/manifest/YYYY-MM-DD.json` (based on `snapshot_at`)

Optional path override if your API-visible snapshot path differs from filesystem layout:

```bash
uv run python export_fixture.py publish \
  --snapshot /tmp/dk-two-sport-bundle.json \
  --root /tmp/dashboard-data \
  --snapshot-path snapshots/live-2026-02-15T01-30-00Z.json
```

Notes:
- The exporter reuses the same `dk_results` data sources/endpoints already in use (contest DB + existing `DraftKings` client methods); no new scraping endpoints are introduced.
- Contest selection is deterministic and includes a `selection.reason` object plus compact candidate summary for transparency.
- Output is byte-stable for tests (`sort_keys`, fixed separators, stable ordering) and omits unavailable optional sections rather than emitting legacy/raw compatibility fields.
- Export output uses a snapshot envelope: `schema_version`, `snapshot_at`, `generated_at`, and `sports` keyed by sport code.
- Each sport snapshot uses the schema-3 contract sections: `status`, `updated_at`, `primary_contest`, `contests`, and `players`.
 - Cookies/auth handling follows existing project mechanisms (`dk_results/draftkings/session.py`, `dk_results/draftkings/cookies.py`); no credentials are printed in logs.

Optional `db_main.py` addendum export for integration testing:

```bash
uv run python db_main.py --sport NBA GOLF --snapshot-out /tmp/live-snapshot.json
```

`--snapshot-out` is opt-in and emits the same schema-3 envelope as the exporter commands; it does not change normal sheet-writing behavior when omitted.

Snapshot operations:

- A scheduled `db_main --snapshot-out` run with no successfully selected contests
  skips snapshot generation and leaves any existing output artifact unchanged.
- To roll back a bad snapshot, restore the last known-good schema-3 artifact (or
  deploy the previous producer version) and rerun the publish step. Runtime
  compatibility with retired snapshot schemas is not supported.

- `db_main.py` updates Google Sheets for a live contest per sport by downloading salary
  and standings CSVs, constructing `Results`, and writing via `DfsSheetService`
  (`db_main.py:main`, `dk_results/sport_processor.py:SportProcessor`,
  `dk_results/draftkings/client.py:download_salary_csv`,
  `dk_results/draftkings/client.py:download_contest_rows`, `dk_results/domain/contest_standings.py:ContestStandings`,
  `dk_results/sheets/dfs_sheet_service.py:DfsSheetService`).
- `find_new_double_ups.py` polls the DraftKings lobby, filters double-up contests using
  sport-specific thresholds, compares against the database, inserts new contests, and
  sends Discord webhook notifications (`find_new_double_ups.py:process_sport`,
  `dk_results/lobby/contest_filter.py:filter_double_ups`, `dk_results/persistence/contestdatabase.py:insert_contests`,
  `dfs_common/discord.py:WebhookSender`).
- `update_contests.py` is a thin CLI: it loads settings, wires the collaborators and
  starts the run. `CompletionProcessor` updates contest status and `positions_paid`
  for entries already in the database and sends Discord bot notifications for
  warning/live/completed events, with de-duplication tracked in a notifications
  table. Those lifecycle notifications are VIP-gated using the DraftKings entrants
  page before-start lookup: a confirmed VIP (`present`) sends, and so does
  `unknown_capped`; `absent` suppresses the warning/live/completed notification for
  that contest, and a plain `unknown` suppresses warning/live but still sends
  completed (`update_contests.py:check_contests_for_completion`,
  `dk_results/completion_processor/processor.py:CompletionProcessor`,
  `dk_results/notifications/vip_presence.py:VipPresence`,
  `dk_results/persistence/notification_store.py:NotificationStore`).
- `bot/discord_bot.py` runs a long-lived Discord bot that exposes contest lookup and
  health commands (see command handlers in `bot/discord_bot.py:contests`,
  `bot/discord_bot.py:live`, `bot/discord_bot.py:upcoming`,
  `bot/discord_bot.py:health`, `bot/discord_bot.py:sports`).

## Discord Bot Commands

The Discord bot responds to the following commands (see handler functions in
`bot/discord_bot.py`):

- `!contests <sport>` -> show a live contest for that sport, with its cash line and VIP scores (`bot/discord_bot.py:contests`)
- `!live` -> the same for every live contest across supported sports, in one card (`bot/discord_bot.py:live`)
- `!upcoming` -> show each sport's upcoming pick, plus one contest for each other draft group locking today, and the VIPs saved for them, by day (`bot/discord_bot.py:upcoming`)
- `!sports` -> list supported sports (`bot/discord_bot.py:sports`)
- `!health` -> bot and host uptime (`bot/discord_bot.py:health`)

Supported sports are derived from `Sport.__subclasses__()` in `domain/sport.py` and
used in CLI/bot choices (`domain/sport.py:Sport`, `db_main.py:main`,
`find_new_double_ups.py:main`, `bot/discord_bot.py:_sport_choices`).

## Configuration (Environment Variables)

Environment variables are read directly in code (see referenced symbols below).

Sample config files are provided to copy/adapt:
`.env.example`, `client_secret.json.sample`, `sheet_gids.yaml.sample`,
`vips.yaml.sample`, `recap_group.yaml.sample` (see files in repo root).

| Variable                        | Used by                                                                                                                                                      | Notes                                                             |
| ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------- |
| `DFS_STATE_DIR`                 | `dfs_common.state.contests_db_path`, `update_contests.py:_contests_db_path`, `bot/discord_bot.py:_db_path`                                                 | Required. Shared state directory containing `contests.db`.        |
| `DISCORD_NOTIFICATIONS_ENABLED` | `dk_results/config.py:ResolvedSettings`, `dk_results/feed/default_writer.py:build_bonus_sender`                                                                | Controls whether `update_contests.py` and the bonus sender send notifications. |
| `DISCORD_BOT_TOKEN`             | `update_contests.py:_build_discord_sender`, `bot/discord_bot.py:main`                                                                                   | Required for bot-based notifications and the Discord service.     |
| `DISCORD_CHANNEL_ID`            | `update_contests.py:_build_discord_sender`, `bot/discord_bot.py:limit_to_channel`                                                                          | Required for bot-based notifications; also gates allowed channel. |
| `DISCORD_WEBHOOK`               | `find_new_double_ups.py:main`                                                                                                                                | Enables webhook-based notifications for double-ups.               |
| `DISCORD_BONUS_WEBHOOK`         | `dk_results/feed/default_writer.py:build_bonus_sender`                                                                                         | Optional dedicated webhook for VIP bonus announcements; falls back to `DISCORD_WEBHOOK`. |
| `DISCORD_RECAP_WEBHOOK`         | `dk_results/cli/weekly_recap.py:main`                                                                                                                        | The only webhook the [weekly recap](#weekly-recap) posts to; unset means no post. |
| `SPREADSHEET_ID`                | `dk_results/sheets/sheets_service.py:build_dfs_sheet_service`, `dk_results/config.py:ResolvedSettings`, `generate_sheet_gids.py:main` | Required for Google Sheets access and sheet link generation.      |
| `SHEET_GIDS_FILE`               | `dk_results/config.py:_load_sheet_gid_map`, `dk_results/config.py:ResolvedSettings`                                                                              | Defaults to `sheet_gids.yaml` (resolved in `config.py`).                   |
| `CONTEST_WARNING_MINUTES`       | `dk_results/config.py:DEFAULT_CONTEST_WARNING_MINUTES`                                                                                                             | Default warning minutes used if schedule file missing.            |
| `DASHBOARD_BASE_URL`            | `dk_results/config.py:ResolvedSettings`                                                                            | Private dashboard origin for Discord links. Unset or empty suppresses Dashboard links while preserving Sheet links. |
| `REPLAY_GIF_ENABLED`, `REPLAY_GIF_DIR`, `REPLAY_GIF_NODE` | `dk_results/config.py:ResolvedSettings` | Replay GIF posting, off unless enabled: see [Replay GIFs](docs/OPERATIONS.md#replay-gifs). |
| `STAT_LINE_EXTRAS_ENABLED` | `dk_results/config.py:ResolvedSettings` | On unless `false`: see [Stat lines](docs/stat-lines.md). |
| `CONTEST_WARNING_SCHEDULE_FILE` | `dk_results/config.py:_load_warning_schedules`                                                                                                               | Defaults to `contest_warning_schedules.yaml`.                     |
| `DISCORD_LOG_FILE`              | `dk_results/config.py:ResolvedSettings`                                                                                                                        | Optional file path for bot logs.                                  |
| `DK_PLATFORM`                   | `dk_results/draftkings/cookies.py:get_browser_cookies`                                                                                                  | Controls cookie source path behavior.                             |
| `COOKIES_DB_PATH`               | `dk_results/draftkings/cookies.py:get_browser_cookies`                                                                                                  | Optional Chromium cookie DB path for DK cookies.                  |

Configuration-dependent executables call `dk_results.config.load_and_apply_settings()`
at startup. It loads the repository `.env` without overriding a non-empty process
environment value, then applies `config.json` defaults. `update_contests` and the
Discord bot call `dk_results.config.load_runtime_settings()`, which runs that
bootstrap and returns one `RuntimeSettings` (including the parsed sheet-gid and
warning-schedule YAML).

Google Sheets access uses the shared `dfs_common` helpers that expect a
`client_secret.json` service account file located in the repository root. The guard in
`dfs_common.sheets.service_account_provider` raises immediately if that file is missing,
so place the credential file at the repo root before running `db_main.py` or the other writers.

## Data Files and Artifacts

- `contests.db` lives under `DFS_STATE_DIR` and stores shared contest state.
  The `contests` table schema is defined only by `ContestDatabase.ensure_schema` (ADR-0006),
  and `contest_notifications` is created by `NotificationStore` for de-duplication
  (`dk_results/persistence/notification_store.py:NotificationStore`).
- Sample config templates live alongside the real files and are safe to share:
  `client_secret.json.sample`, `sheet_gids.yaml.sample`, and `vips.yaml.sample`.
- `contest_warning_schedules.yaml` defines per-sport warning schedules; keys are
  normalized to lowercase and fall back to `default` (`dk_results/config.py:_load_warning_schedules`,
  `dk_results/completion_processor/warnings.py:WarningScheduler`, `contest_warning_schedules.yaml`).
- `contest_vip_presence` caches VIP presence decisions for contest notification
  gating. `present` is sticky, `absent` is refreshed every 10 minutes before start,
  and `absent` becomes sticky after start once the contest is locked in.
- `contest_vip_scans` saves the VIP names entered in each contest locking today, for
  the starting-soon warning and `!upcoming`. The contest the warning is about is marked
  in `contests.vip_followed` and, once it locks, followed until it finishes.
- `sheet_gids.yaml` is a YAML mapping of sheet title to numeric gid; used for building
  sheet links (`dk_results/config.py:_load_sheet_gid_map`).
  It can be generated via `generate_sheet_gids.py` (`generate_sheet_gids.py:main`,
  `dk_results/sheets/sheets_service.py:fetch_sheet_gids`).
- `client_secret.json` is required for Google Sheets service account auth
  (`dk_results/sheets/sheets_service.py:build_dfs_sheet_service`).
- `vips.yaml` is an optional list of VIP usernames used by `db_main.py`
  (`dk_results/vip_lineups.py:load_vips`).
- `salary/` and `contests/` are used to store downloaded CSVs for salary and standings
  (`dk_results/contest_fetch.py:SALARY_DIR`, `dk_results/contest_fetch.py:CONTEST_DIR`,
  `dk_results/draftkings/client.py:download_salary_csv`,
  `dk_results/draftkings/client.py:download_contest_rows`).

## Contest Warning Schedules

`config.py` loads a per-sport warning schedule from
`CONTEST_WARNING_SCHEDULE_FILE` and falls back to `CONTEST_WARNING_MINUTES` when needed;
`WarningScheduler` picks the sport's schedule or `default`
(`dk_results/config.py:_load_warning_schedules`,
`dk_results/completion_processor/warnings.py:WarningScheduler`,
`dk_results/config.py:DEFAULT_CONTEST_WARNING_MINUTES`).

The warning logic compares the next upcoming contest start time to `now` plus each
warning window, so periodic execution is expected (see the window check in
`dk_results/completion_processor/warnings.py:WarningScheduler`).

Default schedule file contents (from `contest_warning_schedules.yaml`):

```yaml
default: [25]
```

## Logging

Logging is configured centrally in `src/dk_results/logging.py` via
`configure_logging()`, with `LOG_LEVEL` controlling root verbosity.

Bonus announcement logging (`dk_results/notifications/bonus_announcements.py`) uses:

- `INFO`: one start line and one completion summary per run (every scheduled execution).
- `DEBUG`: candidate aggregate counts and per-candidate transition lines only when
  `new_count > old_count`.
- `ERROR`: webhook send failures and DB persistence failures.
