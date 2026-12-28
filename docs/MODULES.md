# dk_results — Architecture and module boundaries

This guide records durable architecture: dependency direction, module
interfaces, seams, constraints, and rationale. It is not a catalog of every
symbol or source file. Domain terms live in [`GLOSSARY.md`](../GLOSSARY.md), and
decisions live in [`adr/`](adr/).

## Architecture at a glance

```
Root shims (dkcontests.py, db_main.py, …)      thin sys.path adapters → cli.*
  └─ cli/            argument parsing + wiring  (adapters over deep modules)
  └─ feed/live_selection.py  choose contest → fetch_contest (once per sport)
            ├─ contest_fetch.py ── ContestFetchPort ── draftkings/client.py + session.py + cookies.py
            ├─ collector (snapshot section, built first)
            └─ sport_processor.py  WRITER  (SportProcessor.write)
                  ├─ SheetPort ── sheets/dfs_sheet_service → repository → dfs_common
                  └─ BonusSenderPort ── bot/discord_rest, dfs_common WebhookSender
```

Dependencies point toward pure, dependency-light modules. The two `Protocol`
ports in `sport_processor.py`, `ContestFetchPort` in `contest_fetch.py` and `DkHttpPort` in `vip_lineups.py` are the
load-bearing seams that keep orchestration testable and HTTP, Sheets, and
Discord edges substitutable.

## 1. Orchestration

### Fetch and write — `contest_fetch.py`, `sport_processor.py`, `feed/live_selection.py`

```text
choose contest (live_selection)  ->  ContestRow
fetch_contest(sport, contest)    ->  FetchedContest   # once per sport
collector.collect_snapshot(...)  ->  snapshot sections # built first
SportProcessor.write(fetched)    ->  sheet, cash status, bonuses (never raises)
```

- **Fetch:** `fetch_contest(sport, contest, dk=..., ...)` downloads the salary file
  (`DKSalaries_{sport.name}_{Eastern weekday}.csv`, read as `utf-8-sig`) and the
  standings, parses them and fetches the VIP lineups, returning a `FetchedContest`
  (which carries its `sport`). It never queries the contest DB and takes its own
  narrow `ContestFetchPort`. `StandingsUnavailableError` and `StandsParseError` mean
  "skip this sport"; a failed VIP lineup fetch is logged and leaves the contest
  without VIP lineups. `fetch_with(sources)` binds it to a run's `SnapshotSources`
  (DraftKings port, salary dir, clock, VIPs).
- **Choose:** `feed/live_selection.py` owns contest selection: `select_live_contests`
  and `build_live_snapshot`. Live picks, completed-contest fills and `--contest-id`
  differ only in how the `ContestRow` is chosen. A run reads its clock once, for
  both the completion window and the salary file names. `snapshot_feed` and
  `db_main` share the fetch module and the writer; `db_main --snapshot-out` goes
  through `build_live_snapshot`, so it too fetches each sport once.
- **Completed-contest cache:** `feed/completed_cache.py`. A completed-contest fill
  (ADR-0015) republishes the same contest every run, so `CompletedContestCache.wrap(dk, row)`
  puts a per-contest `SnapshotDkPort` in front of DraftKings: the standings rows, salary
  file, VIP `get_entry`, `get_leaderboard` and `get_draftables` are saved to
  `<DFS_STATE_DIR>/completed_contests/<dk_id>.json` (atomic temp file + rename, keyed by
  `dk_recording.match_key`) and served on later runs, which build the snapshot from
  them and make no DraftKings call. It is used only for the fill, never for a live
  contest or `--contest-id`. An entry is saved only after the sport's section is built,
  so a failed fetch is retried; `purge` drops entries past the completion window and
  unreadable ones; any cache failure is a logged miss, never a failed run.
- **Write:** `SportProcessor.write(fetched)` writes the sheet, persists the cash
  status through `persist_standings_cash_snapshot` (ADR-0011) and announces the
  bonuses through the injected contest DB's connection, each isolated
  (`<output>_write failed sport=...` with a traceback); it never raises an
  `Exception`. `build_live_snapshot` writes every live sport once, after the
  envelope is built or its build failed (the error then propagates), so the
  sheet cannot block a sport and the snapshot cannot block a sheet. A
  completed-contest fill is not written and announces nothing.
- **Seams / adapters:** `SheetPort` (Google Sheets, built via injected
  `sheet_factory: Callable[[str], SheetPort]`) and `BonusSenderPort` (Discord);
  `ContestDatabase` is injected directly and is locally substitutable.
  `feed/default_writer.py` wires the production writer.

### CompletionProcessor — `completion_processor/`

`CompletionProcessor.run(conn) -> None` advances each tracked contest and
announces milestones. It reads its work list from `ContestDatabase`, not
DraftKings.

- **Injected collaborators:** `ContestDatabase` (work list and state writes),
  `ContestResultsPort` (the external DraftKings edge), the `VipPresence` oracle
  (consistent standings snapshot first, ADR-0018),
  and `MilestoneSenderPort` (Discord send and edit); `NotificationStore` is
  built from the run's connection for idempotency, the soft-finish message and
  the contest-end announcements still to send.
- **Suppression policy** (ADR-0008): warning/live require a confirmed VIP
  (`present` or `unknown_capped`); completed/soft-finish suppress only on
  `absent`.
- **Notifications flag:** sends are gated by explicit `notifications_enabled`
  (resolved at the CLI edge from `DISCORD_NOTIFICATIONS_ENABLED`), independent
  of whether a sender is wired. A disabled run still constructs the processor
  and syncs contest state, then short-circuits every send.
- **Collaborator ownership:** `processor.py` builds collaborators from its
  dependencies and runs warnings → sync → soft-finish. `ports.py` holds
  the ports, config, and the `Now` clock (`now(tz)`, default
  `datetime.datetime.now`). `MilestoneAnnouncer` owns suppression, sending, and
  recording; message text is pure. `warnings.py`, `sync.py`, `soft_finish.py`
  and `contest_end.py` (ADR-0010) each own one milestone. `leaderboard_summary.py` (pure)
  decides which VIP facts a soft-finish can support.

### Snapshot v3 — `services/snapshot_v3/`

Collects current DraftKings data, derives analytics, and builds the deterministic
schema-3 JSON envelope consumed downstream. Its single public orchestration
surface is `pipeline.build_snapshot_v3_envelope`.

- **Collection boundary:** `collector.py` owns I/O (DraftKings,
  `ContestDatabase`, salary and standings files) and orchestration. Pure sibling
  modules `contest_selection.py`, `sections.py`, `source_bundle.py`, and
  `vip_normalize.py` handle contest selection, section construction, assembly,
  and VIP normalization. Contest-selection helpers include the selection reason,
  fallback `ContestRow`, state normalization, and **Completed at** guard;
  contest-resolving reads remain in `collector._select_contest`.
  `source_bundle.assemble_source_bundle` is the one step that maps what was read
  to `SourceBundle` fields, in published units; it owns **ownership remaining**,
  **field remaining**, standings truncation, Live golf and VIP normalization.
  `vip_normalize.py` reads the fetched `VipLineup` attributes and gives pool,
  VIP slot and top-remaining rows their `player_key`.
- **Source bundle:** `bundle.py` holds the frozen `SourceBundle` the collector
  returns: contest identity is required, every other section defaults to empty.
  The builder and derive read its attributes; its rows are the published row
  shapes.
- **Sport payload:** `builder.build_sport_payload(bundle, generated_at)` turns
  one `SourceBundle` into its sport payload. It runs every derive step in
  `derive.py`, so the pipeline calls only it for each sport.
- **Collector seam:** `collect_snapshot(..., sources=..., fetched=...)` builds on the
  contest's `FetchedContest` and downloads none of it (without one it calls
  `fetch_with(sources)` itself). It takes one frozen
  `SnapshotSources` (`ports.py`): the two ports, `SnapshotDkPort` and
  `SnapshotContestDbPort`, a `now` clock, the salary directory, the VIP list and
  the **Live golf** source.
  Omitted, `production_sources` builds today's sources, with no Live golf; it
  alone opens the contest DB and closes it on exit. The pipeline opens it once
  per build, with a new Live golf source. Tests pass fakes and values there and
  patch no collector module global; the standings parser and VIP lineup fetcher
  run for real on what the fake DraftKings client serves. It reads each sport's
  draftables once to set player `matchup` by draftable ID; a failed read logs
  one warning and omits `matchup`.
- **Live golf:** `live_golf.py` joins DataGolf's live field onto golf pool rows
  through read_datagolf (ADR-0021), which makes the **Golfer match**, and gives
  the golf sport payload its **Cut distribution** (`live_cut`). `LiveGolfSource`
  fetches at most once and is fail-soft; the pipeline builds one per snapshot
  build, so every golf sport payload shares it. It owns the 50% match-rate gate,
  applied to each golf payload's pool.
- **Validation boundary:** `validate.py` is the interface for blocking
  `validate_v3_envelope` and non-blocking `collect_presence_warnings`. It
  dispatches to `validate_shape.py`, `validate_metrics.py`, `validate_values.py`,
  and `presence_rules.py` for shape, metrics, shared-value, and **Presence rule**
  checks. The public pipeline remains the patch seam for validation.
- **Depth:** high — external collection stays at the boundary and there is one
  schema-3 generation path.

### Contest replay — `contest_replay/`

Builds `results/replay/<contest_id>.json` from stored snapshots, apart from the feed: `discovery` finds contests, `timeline` collects one, `turning` and `assemble` shape the file, `publish` runs it. `live` publishes `results/live-replay/<contest_id>.json` while a contest runs, reusing `timeline` and `assemble`; `snapshot_reader` reads its snapshots and decides when to pass one over; `live_state` keeps its per-contest history, index and lock under `DFS_STATE_DIR`. Both jobs keep `results/replays.json` through `replay_list`, which holds its merge rules, lock and retry queue (also under `DFS_STATE_DIR`); `store` names the keys and the object-store port they share.

### VIP Lineups — `vip_lineups.py`

`fetch_vip_lineups(...)` gathers VIP entries and parses scorecards into
`VipLineup`/`VipPlayer` values. The `DkHttpPort` protocol makes the DraftKings
fetch injectable; `load_vips()` and `build_vip_entries()` complete the module's
interface.

## 2. Domain (pure, dependency-light)

Domain values and parsers sit below external adapters. `parse_contest_standings`
builds `ContestStandings`, which owns standings-derived data and the cash line;
contest metadata stays with callers (ADR-0011). `parse_lineup_string` builds a
validated `Lineup`; `Draftables.from_payload` maps DraftKings draftable IDs to
`Matchup` values without I/O. `Contest.from_lobby` creates the frozen lobby-row
value at the DraftKings boundary, then callers pass it inward unchanged.

`Sport.positions` is the source of truth for roster composition (ADR-0005), and
the sport registry is discovered from subclasses as a read-only `Mapping`.
`end_col_for_sport` and sheet-domain builders provide the ranges and values used
by the Sheets adapter; `data`, `header`, and `lineup_range_for_sport` define its
layout boundaries.
`domain/bonus_rules.py` parses per-sport bonus counts from stats descriptions
for Golf, NBA, MLB, and soccer.
`domain/slot_listings.py` indexes salary-file rows by player and roster slot, so a Showdown Captain resolves to its own salary and draftable ID.
See [`GLOSSARY.md`](../GLOSSARY.md) for domain ownership and vocabulary.

## 3. DraftKings access tier

`draftkings/client.py` is the concrete adapter behind the DraftKings ports (ADR-0001) and owns HTTP access.
`AuthSession` constructs authenticated `requests.Session` instances;
`draftkings/cookies.py` is the cookie acquisition and persistence seam beneath
it. Its `CookieStore` owns the cookie pickle: a cron job (`refresh_cookies.py`)
exports browser cookies with yt-dlp through `export_and_save()`, and every other
path only reads the pickle through `load()`, which warns when it is over 2 hours
old. Payout decoding is centralized in `draftkings/leaderboard.py`: the
`winningValue`, cash items in `winnings[]`, then top-level `payout`/`cash` are
considered, and a non-cash `payoutType` never counts.

## 4. Google Sheets tier

`DfsSheetService` is the concrete `SheetPort` adapter. It calls `dfs_common`'s
`SheetClient` directly, writing every grid as lists with `USER_ENTERED`;
`sheets_service.py` builds the client and service for entry points
(`build_dfs_sheet_service`, `fetch_sheet_gids`). The service owns sheet reads
and writes: clearing standings/lineups, writing player and VIP lineup grids,
updating contest metadata, and reading sheet players and IDs.

**Format plan.** `build_values_for_vip_lineup` and `players_to_values` return
their value grids with `CellFormat(row, col, number_format)` entries, and
`SheetClient.write_values_with_format` writes both together on every write.
This covers the VIP lineup panel and standings grid: Salary, Own, Pts, and
Value. PGA/GOLF standings rows and the VIP lineup footer have no Value cell.
`NumberFormat` only renders numeric cells, so `VipPlayer.pts`/`.value` and
`VipLineup.pts` carry raw numbers, not formatted strings.

## 5. Analytics

`Optimizer` orchestrates behind the `LineupSolver` port and exposes
`get_optimal_lineup()`; LP construction stays private to `PulpHighsSolver`
(ADR-0004). The solver uses HiGHS through PuLP 4 on every platform
(ADR-0019). Returned `SelectedPlayer(player, slot)` values are frozen and do not
mutate their shared `Player`; the salary cap comes from `Sport.salary_cap`.
`domain/game_status.py` is the single owner of DraftKings game-info
classification shared by snapshot "remaining" metrics.
`domain/game_clock.py` turns a live Competition's draftables clock into the
minutes remaining on `games[]`; `domain/draftables.py` calls it.
`analytics/trainfinder.py` defines `TrainFinder`, which clusters users by salary
spent.

## 6. Lobby package (`lobby/`)

The lobby pipeline fetches anonymous DraftKings payloads in `fetch.py`
(ADR-0009): `getcontests?sport=` returns upcoming contests and draft groups,
while `getlivecontests?sport=` returns in-progress contests. `parsing.py`
converts them to `Contest` values. `draft_group_filter.py` owns the `Draft Group
Filter`'s sport-specific qualification rules, including suffix and start window
(ADR-0012, ADR-0017), behind
`filter_draft_groups(groups, sport, *, started=(), stored_draft_groups=frozenset()) -> list[int]`.
`showdown_overlap.py` decides which of several Overlapping Showdowns is tracked
(ADR-0023); for a sport with a `min_start_gap`, `fetch.py` also reads the live
lobby and passes in the started games. `contest_filter.py` owns the
separate double-up selection concern. `common.py`
centralizes date validity, salary-date, and time-window helpers.

## 7. Bot (`bot/`)

`bot/discord_bot.py` is the long-running entry point over the same announcement
and workflow modules as scheduled commands; it registers the contests, live,
upcoming, and health commands. `DiscordRest` is the bot-token REST adapter shaped
for `BonusSenderPort`: it splits messages over 1900 characters, retries a 429
and raises `DiscordSendError` on any other non-2xx response.

## 8. CLI and command adapters

`cli/` modules parse arguments and wire deeper modules; root scripts such as
`dkcontests.py` and `db_main.py` are one-import `sys.path` shims to their CLI
counterparts. `commands/export_fixture.py` owns export behavior behind its CLI.

`cli/update_contests.py` is a thin adapter: it loads `RuntimeSettings`, builds the
Discord sender, DraftKings client and `VipPresence`, and starts
`CompletionProcessor`. The completion workflow lives in
`completion_processor/` (warnings, contest sync, milestone and soft-finish
announcements, message text) with `NotificationStore` as the single writer of the
de-duplication and presence tables, and VIP-presence lookup and announcement
helpers in `notifications/`.

## 9. Cross-cutting infrastructure

- **Runtime configuration:** `config.py` resolves environment values before
  `config.json` and defaults, parses sheet-gid and warning-schedule YAML, and
  owns runtime bootstrap. Executables load repository configuration once and
  pass frozen `RuntimeSettings` inward; imports do not configure the process
  (ADR-0020).
- **Contest persistence:** `ContestDatabase` is the deep SQLite boundary for
  contest rows and is injected into workflows. It owns reads for live, upcoming,
  incomplete, and completion state, plus contest synchronization and standings
  cash snapshot writes. The reads that pick contests (live, candidates, upcoming,
  recently completed) live in `persistence/contest_selection_reads.py` as
  `ContestSelectionReads`, a collaborator `ContestDatabase` owns and forwards to;
  callers still use `ContestDatabase`, which passes it the connection, logger and
  path as callables. `get_contest_by_id` returns the full `ContestRow` and
  `get_live_contest_candidates` returns `LiveContestCandidate` rows in selection
  order (ADR-0006); other queries return tuples. The cash line and VIP rows are written as one
  **Standings cash snapshot** and consumed through one consistent read
  (`get_standings_cash_snapshot`); `!live` must not issue separate reads for
  these facts (ADR-0011). `persistence/sqlite_guard.py` holds `_sqlite_guard`,
  the decorator behind `persist_standings_cash_snapshot` and
  `get_standings_cash_snapshot`: it logs and swallows `sqlite3.Error`
  (ADR-0011), returning `None` unless given a `default_factory`.
  `ContestDatabase` re-imports it. `NotificationStore`
  separately owns notification and VIP-presence state.
- **Snapshot storage:** `ObjectStore` exposes `get_json(key)` and
  `put_json(key, body, content_type)`; `R2ObjectStore` is its boto3 adapter
  (ADR-0007). The feed builds through `feed/live_selection.build_live_snapshot`, so
  per-sport `status`/`error` carries partial failure.
- **Snapshot feed (`feed/`):** `pipeline.run_feed` publishes one built snapshot
  and uploads it, `latest.json` last; `object_store.py` and `r2.py` are the
  storage port and its adapter; `producer_commit.py` resolves the commit the
  snapshot is stamped with. `dk_recording.py` wraps the DraftKings client in
  `RecordingDraftKings`, which keeps each call and its scrubbed answer, and
  writes and reads a recording directory. `record_run.record_feed_run` is
  `snapshot_feed.py --record-dk`: `build_live_snapshot` with only its `dk`
  replaced by the recorder, the rest production wiring. The replay test
  (`tests/feed/test_replay.py`) pins the recorded payload.
- **Bonus announcements:** `notifications/bonus_announcements.py` combines
  bonus deduplication (compare-and-set on a counter) with webhook delivery.
- **Stale-cookie alert:** `notifications/stale_cookie_alert.py` sends the
  snapshot feed's once-per-day (Eastern) Discord alert when the cookie pickle is
  missing or over 2 hours old, deduplicated in `NotificationStore`.
- **Announcements:** `discord_announcements/` owns Discord message text (ADR-0010):
  `announcements.py` the pushed kinds, `reply_cards.py` the bot's cards, and
  `chrome.py` what both share. Import from the package.

## Notes for architecture work

Deletion-test candidates are modules whose removal would concentrate complexity
into callers, and surfaces worth tightening.

1. **`analytics/optimizer.py` — preserve the tightened interface.** `Optimizer`
   exposes only `get_optimal_lineup()`; LP construction is private to
   `PulpHighsSolver` behind `LineupSolver` (ADR-0004, ADR-0019).
2. **`services/snapshot_v3/` — preserve the contract seams.** Extend collection,
   derivation, building, normalization, validation, and serialization behind
   `build_snapshot_v3_envelope` rather than adding another snapshot generation
   surface.
