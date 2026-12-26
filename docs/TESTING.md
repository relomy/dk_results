# Testing & verification

How to run this repo's checks, and how the `dfs-common` dependency is resolved.

## Git hooks

Enable the repository's versioned hooks once per clone:

```bash
git config core.hooksPath .githooks
```

The `pre-commit` hook runs `scripts/check-token-budget.sh` on staged files. It
needs only git and POSIX sh, so it works before `uv sync`. CI runs the same
script on a PR's changed files, as the standalone `token-budget` job in
`.github/workflows/ci.yml` (not part of `verify`), so `--no-verify` does not
bypass the check. For the limit and conditional file-splitting procedure, see
[`docs/WORKFLOW.md`](WORKFLOW.md#token-budget).

The `commit-msg` hook rejects a subject that breaks the
[commit message format](WORKFLOW.md#commit-messages). It runs
`py-standard-commit-subject` with `uv run --frozen`, so it needs `uv sync` first.

## py-standard

The repo follows [py-standard](https://github.com/relomy/py-standard), pinned by
tag as a `dev` group dependency (installed by default).
`scripts/check-quality.sh` runs `py-standard-check` first.

- The base families come first in `[tool.ruff.lint] extend-select`; never use
  `select`. The repo's own rules follow, under a comment saying so.
- Local mode, after `uv sync --locked --all-groups`:
  `uv run --locked py-standard-check --local`.
  Fix a mismatch with `uv sync`.
- Upgrades are manual tag bumps: the tag in `[tool.uv.sources]`, the base
  list, the ruff/ty/xenon pins and `uv.lock`, together.

## Completion checks

Run before reporting any change complete. Use the full suite when the change is
broad; the relevant subset when it's narrow.

- `uv run pytest` — the repository-wide test command.
- `scripts/check-quality.sh` — py-standard check, format check, lint, types, complexity floor, and
  the complexity ratchet against `origin/main` (override with
  `QUALITY_BASE_REF`). The single source for these commands: CI's `verify` job
  runs it too, with `--worktree` equal to the committed `HEAD` on a clean
  checkout. The pre-commit hook does not run it.
- `uv run --group quality scripts/mutate-file.sh SRC_FILE TEST_PATH...` —
  mutmut on one file; a pre-refactor check, not a completion check
  ([Source splits](WORKFLOW.md#source-splits)).
- `uv run scripts/check-pure-move.py [--base REF]` — prove a source split is a
  pure move against the base before opening a PR. The default base is
  `origin/main`; the split procedure is in
  [`docs/WORKFLOW.md`](WORKFLOW.md#splitting-an-over-budget-file).

The pure-move check runs pytest on both trees (the base from `git archive`, on
this venv). It exits 1 when the head collects fewer tests, a base assertion in
`tests/` is missing from the head, a `src/` function changed or lost covered
lines, or a test fails in either tree. It compares assertions (`assert`,
`pytest.raises`/`warns`/`approx`, mock `assert_*` calls) as `ast.unparse` text,
so reformatting passes and edits don't. Functions match by qualified name plus
an AST hash, so they can move between files; module-level lines such as imports
are not compared. Exit 2 means it could not run, for example an unknown ref or
a collection error.

The `quality` group is not installed by default, so these fail with
`Failed to spawn` without `--group quality`.

After changing the snapshot contract models
(`src/dk_results/services/snapshot_v3/models/`), regenerate the committed
schema with `uv run python export_snapshot_schema.py`; a test fails while
`contract/snapshot.schema.json` is stale.

CI also gates that schema against the PR's base branch and fails on a breaking
change unless the PR is labeled `breaking-change` and logs it (see
`docs/SNAPSHOT_SCHEMA.md`, "Compatibility gate"). To run the gate locally:

```bash
git show origin/main:contract/snapshot.schema.json > /tmp/base.schema.json
uv run python check_snapshot_schema_compat.py --base /tmp/base.schema.json
```

## Re-capturing the classic optimizer goldens

`tests/analytics/golden/classic_lineups_main.json` holds the objective of the pre-#64 optimizer (origin/main `5cd789d`) on recorded NFL and NBA files. To re-capture it:

```text
git worktree add /tmp/dk-main 5cd789d
cd /tmp/dk-main && uv sync --locked --all-groups
uv run --locked python <checkout>/tests/analytics/golden/capture_classic_goldens.py > classic_lineups_main.json
```

Copy the output over the golden. The script runs the Optimizer of the checkout it is run from.

## Supplying time in tests

`dk_results.clock.now` raises in tests unless time is synthetic: pass `now=` to the code under test, or run under
`with fixed_clock(<aware datetime>):` (from `tests.clock_lock`; it also decorates a sync test). Contest-DB queries take `now`
too, so they follow the same moment.

## Golden envelopes

`contract/goldens/<scenario>.json` are complete snapshot envelopes built by the
real pipeline (injected collector, real derive, builder and validators, fixed
`generated_at`) from the hand-built bundles in
`tests/services/snapshot_scenarios.py`. `tests/services/test_snapshot_v3_goldens.py`
rebuilds each one and fails while it differs from the committed file.

After an intentional change to the emitted envelope, rewrite every golden in one
step and review the diff:

```bash
UPDATE_GOLDENS=1 uv run pytest tests/services/test_snapshot_v3_goldens.py
```

The `nfl_mid_slate` bundle is itself produced by the real collector from stubbed DraftKings
payloads (standings CSV rows, scorecards, leaderboard), so prod-shaped input quirks reach the golden.
`nfl_live_selection` reuses those payloads but selects its contest by live selection, with state,
metadata and `completed_at` read from a stubbed contest DB. The envelope carries no candidate
summary, so its order is pinned in `test_snapshot_v3_collector_contest_resolution.py`.
`nba_showdown` also runs the real collector, on a Showdown salary file that lists every player
as Captain and as UTIL.

To add a scenario, write one bundle builder and add one `Scenario` entry to
`SCENARIOS` in `tests/services/snapshot_scenarios.py`, then run the command above.
Builders that drive the real collector live in their own `tests/services/scenario_<name>.py`.

## Recording a feed run

`tests/feed/test_replay.py` replays a recorded feed run through `build_live_snapshot` and requires
the recorded payload exactly. `tests/feed/recorded_run/` holds the recording: one directory of
`recording.json` (the DraftKings calls, clock, VIP list, sports, and two reports: `divergent_duplicates`
and `scrubbed_fields`), `contests.json` (the `contests` rows the run read, before it ran),
`payload.json` (the snapshot) and the raw `salary_*.csv` / `standings_*.csv` files. The replay
serves each DraftKings call from the recording, fails loudly on a call it lacks, seeds a temp
contest DB through `ContestDatabase`, fixes the clock and VIPs, and uses fake sheets and a fake
Discord sender.

Calls match on method and the arguments that pick the data (not timeouts, sessions or local
paths). Every call to one match key gets that key's **last** recorded response: today the feed
fetched each sport twice (the processor, then the collector) and the snapshot was built from the
second fetch; since #398 it fetches once (`tests/feed/test_fetch_once.py` counts the downloads), so
the test passes unchanged either way. The recorder
writes the keys whose repeated calls got different answers to `divergent_duplicates`.

Only the timestamps the feed stamps from its own clock are normalized, by name: the envelope's
`generated_at` and `snapshot_at`, and per sport `updated_at`, `primary_contest.selected_at` and
each contest's `live_metrics.updated_at` and `metrics.updated_at`. Every other field must match.

The recording is scrubbed (secret-named keys dropped, webhook URLs, bearer tokens and cookies
replaced). `scrubbed_fields` names each dropped field as `<method>: <path>`, and
`tests/feed/test_dk_recording.py` fails if any other part of the recording carries a secret.

The committed recording is a real Pi run from 2026-12-13 15:16 ET: a live NFL slate, plus the NBA
contest that had completed inside the selection window. The tests that exercise the recorder itself
record the NFL mid-slate golden scenario instead (the `record_synthetic_scenario` fixture in
`tests/feed/conftest.py`).

The repo is public, so the committed recording is anonymized: every DraftKings username, entry
key and lineup id is a stand-in (`user0001`, `9000000001`, `8000000001`), and `test_dk_recording.py`
fails on any other. That stops casual reading and search, not a determined lookup: the contest ids
and scores are real, and DraftKings shows a contest's leaderboard to any logged-in user. To replace
it, record on
the Pi while 2-3 sports are live, in the dk_results checkout, the way the cron job runs the feed
(`docs/OPERATIONS.md`):

```bash
.venv/bin/python snapshot_feed.py --record-dk /tmp/dk_recording
```

The cron job runs the feed every 5 minutes (`docs/OPERATIONS.md`). Start this right
after a cron tick, once that run has finished (`pgrep -f "[p]ython snapshot_feed"` prints
nothing; the brackets stop it matching its own shell), so it does not overlap the cron's run on
either side. `--record-dk DIR` is the normal feed run (it uploads and writes sheets and Discord
messages as usual) plus the recording. Copy `DIR` to the dev machine, outside the repo, then in a
dev checkout:

```bash
rm -rf tests/feed/recorded_run
uv run python scripts/prepare-recording.py /path/to/dk_recording tests/feed/recorded_run 2026-12-10
uv run pytest tests/feed
```

and commit `tests/feed/recorded_run/`. The script:

- swaps every username, entry key, lineup id and DraftKings user id for a stand-in, keeping the
  originals' sort order (the feed breaks rank ties by username, then entry key), and fails if an
  original survives;
- drops the contest rows that had not started when the run was recorded: the DB's live query
  compares `start_date` with the wall clock, so such a row would go live in a later replay
  (`test_dk_recording.py` fails on one);
- prunes `contests.json` to the rows still open or starting on or after its last argument: set it
  a few days before the recording, so the selection window's completed contests stay;
- trims each `get_draftables` draftable to the fields `Draftables.from_payload` parses (about 3 MB
  the feed ignores). If that model starts parsing a new field, record again.

Live golf is not recorded (DataGolf is not a DraftKings call), so record while golf is idle or not
requested (`-s` the other sports), or the replay lacks its `live_golf` fields.

## dfs-common is a git dependency

`dfs-common` is sourced from the private `relomy/dfs-common` GitHub repo, pinned
to a release tag in `[tool.uv.sources]`.

No sibling `../dfs-common` checkout is required — `uv sync` clones the
dependency directly over HTTPS. This requires non-interactive GitHub read
access to the private repo:

- **Local dev**: a git credential helper (e.g. `gh auth login`, macOS Keychain)
  that already authenticates `https://github.com` requests.
- **Claude/Codex cloud sessions**: add `relomy/dfs-common` to the session's
  repo scope; the session's GitHub App credentials authenticate the clone
  automatically. No manual sibling clone is needed anymore.
- **CI**: the `DFS_COMMON_CHECKOUT_TOKEN` secret is rewritten into a git
  `insteadOf` URL before `uv sync` runs (see `.github/workflows/ci.yml`).

If dependency installation fails with a git authentication error, the fix is
to make sure one of the above credential sources is in place — not to clone a
sibling directory.

## Explicit dependency refreshes

The `pyproject.toml` source tag decides which `dfs-common` release this repo
uses, and `uv.lock` records the exact commit it resolved to. Routine
`uv sync` / `uv run pytest` install whatever is already locked, so a new
release is never picked up silently.

To take a new `dfs-common` release, bump its `tag` in `[tool.uv.sources]`,
then refresh the lock entry:

```bash
uv lock --upgrade-package dfs-common
uv sync
uv run pytest
```

Commit the `pyproject.toml` and `uv.lock` diff once the new release has been
tested — it is a new shared-library revision, not noise, and should go through
normal review. `complexity-ratchet` is pinned by tag the same way.

## Locked verification

Use `uv sync --locked` (or `uv run --locked ...`) for any command that must
verify the environment without rewriting `uv.lock` — this is what CI runs. It
fails clearly, instead of silently re-resolving, when `pyproject.toml` and
`uv.lock` have drifted apart.

## Temporary local editable-path override

While actively developing unpublished changes in `dfs-common` itself, you can
temporarily point this repo at a sibling checkout instead of the git
dependency:

```toml
[tool.uv.sources]
dfs-common = { path = "../dfs-common", editable = true }
```

Run `uv sync` to pick it up. This is an exceptional, temporary development
step — revert `pyproject.toml` (and regenerate `uv.lock` back to the git
source) before committing, so normal local, CI, and cloud runs stay on the
git-based dependency.
