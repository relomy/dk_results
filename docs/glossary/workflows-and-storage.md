# Workflows and storage

Part of the [glossary](../../GLOSSARY.md); terms shared across areas live there.

**SportProcessor**:
The workflow that processes one live sport: parse its contest's standings, write them to the sheet, announce bonuses, and record the **cash line**. Module: `sport_processor.py`.

**ContestDatabase**:
The single boundary for reading and writing contest rows in SQLite (live, upcoming, incomplete, and completion state). Module: `persistence/contestdatabase.py`.
_Avoid_: NotificationStore (owns notification/presence rows, not contests); ContestResultsPort (live DraftKings readouts, not stored rows).

**ContestRow**:
The named, frozen shape of one contest read by ID, complete with state, completion, prize pool, per-user entry limit and `completed_at`, from `ContestDatabase` or from a DraftKings contest detail. See ADR-0006.
