import json
from argparse import Namespace

import dk_results.commands.export_fixture as export_command


def test_run_export_bundle_writes_two_sports(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)

    def _fake_build_snapshot_v3_envelope(selected_contests, *, standings_limit, generated_at=None, open_sources=None):
        assert selected_contests == {"NBA": 123, "GOLF": 456}
        assert standings_limit == 42
        return {
            "schema_version": 3,
            "snapshot_at": "2026-02-14T10:00:00Z",
            "generated_at": "2026-02-14T10:00:00Z",
            "sports": {
                "nba": {"primary_contest": {"contest_id": "123"}},
                "golf": {"primary_contest": {"contest_id": "456"}},
            },
        }

    monkeypatch.setattr(export_command, "build_snapshot_v3_envelope", _fake_build_snapshot_v3_envelope)
    out = tmp_path / "bundle.json"
    args = Namespace(
        item=["NBA:123", "GOLF:456"],
        out=str(out),
        standings_limit=42,
    )

    rc = export_command.run_export_bundle(args)
    payload = out.read_text(encoding="utf-8")

    assert rc == 0
    assert '"schema_version":3' in payload
    assert '"nba"' in payload
    assert '"golf"' in payload
    assert '"contest_id":"123"' in payload
    assert '"contest_id":"456"' in payload


def test_run_export_bundle_applies_generated_at_override(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    called = {}

    def _fake_build_snapshot_v3_envelope(selected_contests, *, standings_limit, generated_at=None, open_sources=None):
        called["generated_at"] = generated_at
        return {
            "schema_version": 3,
            "snapshot_at": generated_at,
            "generated_at": generated_at,
            "sports": {"nba": {"primary_contest": {"contest_id": "123"}}},
        }

    monkeypatch.setattr(export_command, "build_snapshot_v3_envelope", _fake_build_snapshot_v3_envelope)
    out = tmp_path / "bundle-generated-at.json"
    args = Namespace(
        item=["NBA:123"],
        out=str(out),
        standings_limit=42,
        generated_at="2026-02-25T11:22:33.999+00:00",
    )

    rc = export_command.run_export_bundle(args)
    payload = json.loads(out.read_text(encoding="utf-8"))

    assert rc == 0
    assert called["generated_at"] == "2026-02-25T11:22:33.999+00:00"
    assert payload["generated_at"] == "2026-02-25T11:22:33Z"


def test_run_export_fixture_applies_generated_at_override(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    called = {}

    monkeypatch.setattr(
        export_command,
        "build_snapshot_v3_envelope",
        lambda *_args, **kwargs: (
            called.update({"generated_at": kwargs.get("generated_at")})
            or {
                "schema_version": 3,
                "snapshot_at": kwargs.get("generated_at"),
                "generated_at": kwargs.get("generated_at"),
                "sports": {"nba": {"primary_contest": {"contest_id": "123"}}},
            }
        ),
    )
    out = tmp_path / "fixture-generated-at.json"
    args = Namespace(
        sport="NBA",
        contest_id=123,
        out=str(out),
        standings_limit=42,
        generated_at="2026-02-25T11:22:33.999+00:00",
    )

    rc = export_command.run_export_fixture(args)
    payload = json.loads(out.read_text(encoding="utf-8"))

    assert rc == 0
    assert called["generated_at"] == "2026-02-25T11:22:33.999+00:00"
    assert payload["generated_at"] == "2026-02-25T11:22:33Z"


def test_run_export_bundle_emits_contests_primary_contest_and_players(monkeypatch, tmp_path, canonical_contest_seed):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)

    def _fake_build_snapshot_v3_envelope(_selected_contests, *, standings_limit, generated_at=None, open_sources=None):
        return {
            "schema_version": 3,
            "snapshot_at": "2026-02-14T10:00:00Z",
            "generated_at": "2026-02-14T10:00:00Z",
            "sports": {
                "nba": {
                    "status": "ok",
                    "updated_at": "2026-02-14T10:00:00Z",
                    "players": [{"name": "Player One"}],
                    "primary_contest": {"contest_id": "123", "contest_key": "nba:123"},
                    "contests": [
                        {
                            **canonical_contest_seed(contest_id="123", name="NBA contest", sport="nba"),
                            "contest_key": "nba:123",
                        }
                    ],
                },
                "golf": {
                    "status": "ok",
                    "updated_at": "2026-02-14T10:00:00Z",
                    "players": [],
                    "primary_contest": {"contest_id": "456", "contest_key": "golf:456"},
                    "contests": [
                        {
                            **canonical_contest_seed(contest_id="456", name="GOLF contest", sport="golf"),
                            "contest_key": "golf:456",
                        }
                    ],
                },
            },
        }

    monkeypatch.setattr(export_command, "build_snapshot_v3_envelope", _fake_build_snapshot_v3_envelope)

    out = tmp_path / "bundle-contract.json"
    rc = export_command.run_export_bundle(
        Namespace(
            item=["NBA:123", "GOLF:456"],
            out=str(out),
            standings_limit=42,
        )
    )
    payload = json.loads(out.read_text(encoding="utf-8"))

    assert rc == 0
    assert payload["schema_version"] == 3
    assert sorted(payload["sports"].keys()) == ["golf", "nba"]
    assert payload["sports"]["nba"]["primary_contest"]["contest_id"] == "123"
    assert payload["sports"]["golf"]["contests"][0]["contest_id"] == "456"
    assert payload["sports"]["nba"]["players"][0]["name"] == "Player One"
