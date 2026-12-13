"""db_main.main and the snapshot payload writer and builder."""

import json
import logging
import os
from argparse import Namespace
from collections import OrderedDict
from types import SimpleNamespace

from dk_results.cli import db_main


def _fetched(dk_id: int) -> SimpleNamespace:
    return SimpleNamespace(contest=SimpleNamespace(dk_id=dk_id))


class _Wiring:
    """What ``main`` built and did: the writer's vips and writes, and the sports it selected."""

    def __init__(self) -> None:
        self.vips: list[str] | None = None
        self.written: list[tuple[str, int]] = []
        self.selected_sports: list[str] = []
        self.load_vips_calls = 0


def _wire(monkeypatch, tmp_path, *, args: Namespace, live: dict[str, int] | None = None) -> _Wiring:
    """Stub every edge of ``main``; ``live`` maps the sports the database finds live to their contest IDs."""
    wiring = _Wiring()
    live_contests: dict[str, int] = live or {}

    class _FakeProcessor:
        def write(self, sport, fetched):
            wiring.written.append((sport.name, fetched.contest.dk_id))

    def _build_processor(*, vips, **_kwargs):
        wiring.vips = vips
        return _FakeProcessor()

    def _select(_contest_db, sport_names, _choices, _fetch):
        wiring.selected_sports = list(sport_names)
        return {name: _fetched(live_contests[name]) for name in sport_names if name in live_contests}

    def _load_vips():
        wiring.load_vips_calls += 1
        return ["UserA"]

    monkeypatch.setattr(db_main, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(db_main.state, "contests_db_path", lambda: tmp_path / "contests.db")
    monkeypatch.setattr(db_main, "ContestDatabase", lambda _path: object())
    monkeypatch.setattr(db_main, "DraftKings", lambda: object())
    monkeypatch.setattr(db_main, "load_vips", _load_vips)
    monkeypatch.setattr(db_main, "build_default_processor", _build_processor)
    monkeypatch.setattr(db_main, "select_live_contests", _select)
    monkeypatch.setattr(db_main.argparse.ArgumentParser, "parse_args", lambda _self: args)
    return wiring


def _fake_snapshot(
    selected_contests, *, standings_limit: int, generated_at=None, producer_commit=None, open_sources=None
):
    assert selected_contests == {"NFL": 111, "GOLF": 222}
    stamp = generated_at or "2026-02-14T10:00:00Z"
    return {
        "schema_version": 3,
        "snapshot_at": stamp,
        "generated_at": stamp,
        "sports": {"nfl": {"primary_contest": {"contest_id": "111"}, "contests": [{}]}, "golf": {"contests": [{}]}},
    }


def _assert_envelope(payload: dict) -> None:
    assert payload["schema_version"] == 3
    assert sorted(payload["sports"].keys()) == ["golf", "nfl"]
    assert payload["sports"]["nfl"]["primary_contest"]["contest_id"] == "111"
    assert len(payload["sports"]["golf"]["contests"]) == 1
    assert payload["generated_at"].endswith("Z")
    assert payload["snapshot_at"].endswith("Z")


def _args(**overrides) -> Namespace:
    fields = {"sport": ["NFL"], "nolineups": False, "verbose": False, "snapshot_out": None, "standings_limit": 123}
    return Namespace(**{**fields, **overrides})


def test_main_snapshot_out_writes_opt_in_envelope(monkeypatch, tmp_path):
    out = tmp_path / "snapshot.json"
    wiring = _wire(
        monkeypatch,
        tmp_path,
        args=_args(sport=["NFL", "GOLF"], snapshot_out=str(out)),
        live={"NFL": 111, "GOLF": 222},
    )

    monkeypatch.setattr(db_main, "build_snapshot_v3_envelope", _fake_snapshot)

    db_main.main()

    _assert_envelope(json.loads(out.read_text(encoding="utf-8")))
    assert wiring.written == [("NFL", 111), ("GOLF", 222)]


def test_main_snapshot_out_skips_and_preserves_existing_output_when_no_contests(monkeypatch, tmp_path):
    out = tmp_path / "snapshot.json"
    original = '{"schema_version":3,"sports":{"nba":{}}}\n'
    out.write_text(original, encoding="utf-8")
    _wire(monkeypatch, tmp_path, args=_args(snapshot_out=str(out)))

    db_main.main()

    assert out.read_text(encoding="utf-8") == original


def test_main_verbose_enables_debug_without_mutating_log_level_env(monkeypatch, tmp_path):
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    _wire(monkeypatch, tmp_path, args=_args(verbose=True))
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    root.handlers.clear()

    db_main.main()

    assert root.level == logging.DEBUG
    assert os.environ["LOG_LEVEL"] == "INFO"


def test_main_verbose_flag_is_boolean(monkeypatch, tmp_path):
    _wire(monkeypatch, tmp_path, args=_args())
    observed: dict[str, str | None] = {"action": None}
    original_add_argument = db_main.argparse.ArgumentParser.add_argument

    def _capture_add_argument(parser, *names, **kwargs):
        if "--verbose" in names:
            observed["action"] = kwargs.get("action")
        return original_add_argument(parser, *names, **kwargs)

    monkeypatch.setattr(db_main.argparse.ArgumentParser, "add_argument", _capture_add_argument)

    db_main.main()

    assert observed["action"] == "store_true"


def test_main_verbose_uses_explicit_logging_override(monkeypatch, tmp_path):
    _wire(monkeypatch, tmp_path, args=_args(verbose=True))
    observed: list[str | int | None] = []
    monkeypatch.setattr(db_main, "configure_logging", lambda level_override=None: observed.append(level_override))

    db_main.main()

    assert observed == ["DEBUG"]


def test_main_loads_vips_once_per_invocation_and_writes_each_live_sport(monkeypatch, tmp_path):
    wiring = _wire(monkeypatch, tmp_path, args=_args(sport=["NFL", "GOLF"]), live={"NFL": 1, "GOLF": 2})

    db_main.main()

    assert wiring.load_vips_calls == 1
    assert wiring.vips == ["UserA"]
    assert wiring.selected_sports == ["NFL", "GOLF"]
    assert wiring.written == [("NFL", 1), ("GOLF", 2)]


def test_write_snapshot_payload_is_byte_stable(tmp_path):
    out = tmp_path / "stable.json"
    payload = OrderedDict(
        [
            ("snapshot_at", "2026-01-01T00:00:00Z"),
            ("sports", {"nfl": {"b": 2, "a": 1}}),
            ("schema_version", 3),
            ("generated_at", "2026-01-01T00:00:00Z"),
        ]
    )

    db_main.write_snapshot_payload(out, payload)

    assert out.read_text(encoding="utf-8") == (
        "{\n"
        '  "generated_at":"2026-01-01T00:00:00Z",\n'
        '  "schema_version":3,\n'
        '  "snapshot_at":"2026-01-01T00:00:00Z",\n'
        '  "sports":{\n'
        '    "nfl":{\n'
        '      "a":1,\n'
        '      "b":2\n'
        "    }\n"
        "  }\n"
        "}\n"
    )


def test_build_snapshot_payload_forwards_the_producer_commit_to_the_envelope_builder(monkeypatch):
    captured: dict = {}

    def _fake(selected_contests, *, standings_limit, producer_commit, open_sources):
        captured.update(selected=selected_contests, producer_commit=producer_commit, open_sources=open_sources)
        return {}

    monkeypatch.setattr(db_main, "build_snapshot_v3_envelope", _fake)
    sha = "0123456789abcdef0123456789abcdef01234567"

    db_main.build_snapshot_payload({"NBA": 1}, producer_commit=sha)

    assert captured == {
        "selected": {"NBA": 1},
        "producer_commit": sha,
        "open_sources": db_main.production_sources_with_live_golf,
    }
