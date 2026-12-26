# Repository Instructions

dk_results is operational tooling for DraftKings contest tracking, Google Sheets
updates, and Discord notifications.

## Essentials

- Run everything through `uv`; `uv sync` builds the venv.
- Source in `src/`, tests in `tests/`.
- Dependency groups: `test` and `dev` (py-standard) are installed by default; `quality` (Ruff, Ty, Xenon,
  complexity-ratchet) needs `--group quality`.
- `dfs-common` is a git dependency; read `docs/TESTING.md` when a `uv`
  command fails while building the venv.
- Changes under `src/dk_results/services/snapshot_v3/` update `docs/SNAPSHOT_SCHEMA.md` (and the per-metric pages in `docs/snapshot-schema/`), the exported `contract/snapshot.schema.json` and the goldens in `contract/goldens/` in the same PR; relomy/dk_dashboard checks itself against the feed.

## Boundaries

- Keep edits in this repository.
- Ask before changing public outputs or integrations.
- Ask before changing `../dfs-common` or any other repository.

## Further instructions

Read these when the task calls for them:

- **Testing & verification** — `docs/TESTING.md`: the checks to run before
  reporting a change complete, and the `dfs-common` build gotcha.
- **Development workflow** — `docs/WORKFLOW.md`: read when choosing a branch or
  base, opening or reviewing a PR, or deciding merge procedure; it also covers
  token budget, file splitting, commit message format, and handoff report.
- **Pi operations** — `docs/OPERATIONS.md`: read when a task touches what a
  Raspberry Pi cron job does or logs. For schedules, deploying or rebuilding the
  Pi, read the same path in the private repo `relomy/dfs_ops`.

## Agent skills

### Issue tracker

When creating, reading, updating, labeling, commenting on, or closing an issue, use GitHub Issues for `relomy/dk_results`. Read `docs/agents/issue-tracker.md` first for the command conventions.

### Triage labels

When triaging an issue or changing its triage label, read `docs/agents/triage-labels.md` and use its mapping.

### Domain docs

Before exploring an unfamiliar area or making a design/refactor decision, read `docs/agents/domain.md`; it directs you to `GLOSSARY.md` and relevant ADRs for this single-context repo.
