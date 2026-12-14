from argparse import Namespace

import dk_results.commands.export_fixture as export_command
from dk_results.cli import export_fixture


def test_cli_export_fixture_calls_snapshot_v3_envelope_builder(monkeypatch, tmp_path):
    called = {}

    def fake_build_snapshot_v3_envelope(selected_contests, *, standings_limit, generated_at=None, open_sources=None):
        called["selected_contests"] = selected_contests
        called["standings_limit"] = standings_limit
        called["generated_at"] = generated_at
        return {
            "schema_version": 3,
            "snapshot_at": "2026-02-14T10:00:00Z",
            "generated_at": "2026-02-14T10:00:00Z",
            "sports": {
                "nba": {
                    "status": "ok",
                    "updated_at": "2026-02-14T10:00:00Z",
                    "players": [],
                    "primary_contest": {
                        "contest_id": "1",
                        "contest_key": "nba:1",
                        "selection_reason": {"mode": "explicit_id"},
                        "selected_at": "2026-02-14T10:00:00Z",
                    },
                    "contests": [],
                }
            },
        }

    monkeypatch.setattr(export_command, "build_snapshot_v3_envelope", fake_build_snapshot_v3_envelope)
    args = Namespace(
        sport="nba",
        contest_id=None,
        out=str(tmp_path / "snapshot.json"),
        standings_limit=500,
    )
    rc = export_command.run_export_fixture(args)

    assert rc == 0
    assert called["selected_contests"] == {"NBA": None}
    assert called["standings_limit"] == 500


def test_cli_export_fixture_defaults_out_path_when_missing(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(
        export_command,
        "build_snapshot_v3_envelope",
        lambda *_args, **_kwargs: {
            "schema_version": 3,
            "snapshot_at": "2026-02-14T10:00:00Z",
            "generated_at": "2026-02-14T10:00:00Z",
            "sports": {
                "nba": {
                    "status": "ok",
                    "updated_at": "2026-02-14T10:00:00Z",
                    "players": [],
                    "primary_contest": {
                        "contest_id": "42",
                        "contest_key": "nba:42",
                        "selection_reason": {"mode": "explicit_id"},
                        "selected_at": "2026-02-14T10:00:00Z",
                    },
                    "contests": [],
                }
            },
        },
    )
    args = Namespace(
        sport="nba",
        contest_id=None,
        out=None,
        standings_limit=500,
    )

    rc = export_command.run_export_fixture(args)
    assert rc == 0
    assert (tmp_path / "fixtures" / "nba-42-fixture.json").exists()


def test_standalone_main_routes_export_fixture(monkeypatch, tmp_path):
    called = {}

    def fake_run(args):
        called["sport"] = args.sport
        called["out"] = args.out
        return 0

    monkeypatch.setattr(export_fixture, "run_export_fixture", fake_run)
    rc = export_fixture.main(
        [
            "--sport",
            "NBA",
            "--out",
            str(tmp_path / "out.json"),
        ]
    )
    assert rc == 0
    assert called["sport"] == "NBA"


def test_standalone_main_bundle_routes_export_bundle(monkeypatch, tmp_path):
    called = {}

    def fake_bundle(args):
        called["items"] = list(args.item)
        called["out"] = args.out
        return 0

    monkeypatch.setattr(export_fixture, "run_export_bundle", fake_bundle)
    rc = export_fixture.main(
        [
            "bundle",
            "--item",
            "NBA:123",
            "--item",
            "GOLF:456",
            "--out",
            str(tmp_path / "bundle.json"),
        ]
    )
    assert rc == 0
    assert called["items"] == ["NBA:123", "GOLF:456"]


def test_standalone_main_bundle_routes_from_sys_argv(monkeypatch, tmp_path):
    called = {}

    def fake_bundle(args):
        called["items"] = list(args.item)
        return 0

    monkeypatch.setattr(export_fixture, "run_export_bundle", fake_bundle)
    monkeypatch.setattr(
        export_fixture.sys,
        "argv",
        [
            "export_fixture.py",
            "bundle",
            "--item",
            "NBA:123",
            "--item",
            "GOLF:456",
            "--out",
            str(tmp_path / "bundle.json"),
        ],
    )
    rc = export_fixture.main()
    assert rc == 0
    assert called["items"] == ["NBA:123", "GOLF:456"]


def test_standalone_main_publish_routes_publish_helper(monkeypatch, tmp_path):
    called = {}

    def fake_publish(args):
        called["snapshot"] = args.snapshot
        called["root"] = args.root
        return 0

    monkeypatch.setattr(export_fixture, "run_publish_snapshot", fake_publish)
    rc = export_fixture.main(
        [
            "publish",
            "--snapshot",
            str(tmp_path / "snapshots" / "live.json"),
            "--root",
            str(tmp_path / "public"),
        ]
    )

    assert rc == 0
    assert called["snapshot"].endswith("live.json")
    assert called["root"].endswith("public")
