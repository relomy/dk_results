"""Export the snapshot contract's JSON Schema to its committed, stable path.

    uv run python export_snapshot_schema.py
    uv run python export_snapshot_schema.py --replay

Writes ``contract/snapshot.schema.json`` from the pydantic contract models in
``dk_results.services.snapshot_v3.models``. The file is generated: re-run this
command after changing the models and commit the result; never edit it by hand.
``--replay`` does the same for ``contract/replay.schema.json``, from ``dk_results.contest_replay.models``,
and ``--replay-list`` for ``contract/replay-list.schema.json``.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from pathlib import Path

from dk_results.contest_replay import replay_json_schema, replay_list_json_schema
from dk_results.paths import repo_file
from dk_results.services.json_stable import to_stable_json
from dk_results.services.snapshot_v3.models.envelope import snapshot_json_schema

SCHEMA_PATH = ("contract", "snapshot.schema.json")
REPLAY_SCHEMA_PATH = ("contract", "replay.schema.json")
REPLAY_LIST_SCHEMA_PATH = ("contract", "replay-list.schema.json")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="export_snapshot_schema.py")
    parser.add_argument(
        "--out",
        type=Path,
        help="Output path (default: the committed schema: snapshot, or the one --replay or --replay-list names).",
    )
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--replay", action="store_true", help="Export the contest replay file's schema instead.")
    which.add_argument("--replay-list", action="store_true", help="Export the replay list's schema instead.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    path, schema = SCHEMA_PATH, snapshot_json_schema
    if args.replay:
        path, schema = REPLAY_SCHEMA_PATH, replay_json_schema
    elif args.replay_list:
        path, schema = REPLAY_LIST_SCHEMA_PATH, replay_list_json_schema
    out: Path = args.out or repo_file(*path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(to_stable_json(schema()), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
