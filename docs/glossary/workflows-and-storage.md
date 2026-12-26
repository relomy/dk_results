# Workflows and storage

Part of the [glossary](../../GLOSSARY.md); terms shared across areas live there.

**SportProcessor**:
The writer of one live sport's **FetchedContest**: `write(fetched)` writes the sheet, announces bonuses and records the **cash line**, each isolated so a failing output is logged and the rest still run. It never raises an `Exception`, so it cannot keep a sport out of the snapshot; it runs even when the snapshot build fails, so the snapshot cannot keep a sheet from being written. Module: `sport_processor.py`.

**ContestDatabase**:
The single boundary for reading and writing contest rows in SQLite (live, upcoming, incomplete, and completion state). Module: `persistence/contestdatabase.py`; it forwards its contest selection reads to a collaborator in `persistence/contest_selection_reads.py`.
_Avoid_: NotificationStore (owns notification/presence rows, not contests); ContestResultsPort (live DraftKings readouts, not stored rows).

**ContestRow**:
The named, frozen shape of one contest read by ID, complete with state, completion, prize pool, per-user entry limit and `completed_at`, from `ContestDatabase` or from a DraftKings contest detail. See ADR-0006.
