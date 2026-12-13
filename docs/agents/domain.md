# Domain Docs

How the engineering skills should consume this repo's domain documentation when exploring the codebase.

## Before exploring, read these

- **`GLOSSARY.md`** — domain vocabulary for this repo: each term's definition, its module, and words to avoid. Read it first, then the topic page in `docs/glossary/` it links for the area you are working in.
- **`docs/MODULES.md`** — architecture, module boundaries, interfaces, and
  deepening candidates when exploring or changing an area.
- **`docs/adr/`** — read ADRs that touch the area you're about to work in.

If any of these files don't exist, **proceed silently**. Don't flag their absence; don't suggest creating them upfront. The producer skill (`/grill-with-docs`) creates them lazily when terms or decisions actually get resolved.

## File structure

Single-context repo:

```
/
├── GLOSSARY.md
├── docs/
│   ├── MODULES.md
│   ├── adr/
│   │   └── 0001-example.md
│   ├── agents/
│   └── glossary/
│       └── <topic>.md
└── src/
```

## Use the glossary's vocabulary

When your output names a domain concept (in an issue title, a refactor proposal, a hypothesis, a test name), use the term as defined in `GLOSSARY.md` or its topic pages. Don't drift to synonyms the glossary explicitly avoids.

If the concept you need isn't in the glossary yet, that's a signal — either you're inventing language the project doesn't use (reconsider) or there's a real gap (note it for `/grill-with-docs`).

A new term goes on the topic page for its area, or in `GLOSSARY.md` itself if it is shared across areas.

## Flag ADR conflicts

If your output contradicts an existing ADR, surface it explicitly rather than silently overriding:

> _Contradicts ADR-0007 (example decision) — but worth reopening because…_
