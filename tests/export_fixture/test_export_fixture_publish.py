import json
from argparse import Namespace

import dk_results.commands.export_fixture as export_command
from dk_results.services.json_stable import to_stable_json


def test_run_publish_snapshot_deduplicates_manifest_by_path(tmp_path):
    root = tmp_path / "public"
    snapshot_file = root / "snapshots" / "live-1.json"
    snapshot_file.parent.mkdir(parents=True, exist_ok=True)
    snapshot_file.write_text(
        to_stable_json(
            {
                "schema_version": 3,
                "snapshot_at": "2026-02-15T01:30:00Z",
                "generated_at": "2026-02-15T01:30:05Z",
                "sports": {
                    "nba": {
                        "status": "ok",
                        "updated_at": "2026-02-15T01:30:00Z",
                        "contests": [{"state": "live"}],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    args = Namespace(
        snapshot=str(snapshot_file),
        root=str(root),
        snapshot_path=None,
        latest_out=None,
        manifest_dir=None,
    )
    assert export_command.run_publish_snapshot(args) == 0

    snapshot_file.write_text(
        to_stable_json(
            {
                "schema_version": 3,
                "snapshot_at": "2026-02-15T01:35:00Z",
                "generated_at": "2026-02-15T01:35:05Z",
                "sports": {
                    "nba": {
                        "status": "ok",
                        "updated_at": "2026-02-15T01:35:00Z",
                        "contests": [{"state": "completed"}],
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    assert export_command.run_publish_snapshot(args) == 0

    manifest = json.loads((root / "manifest" / "2026-02-15.json").read_text(encoding="utf-8"))
    assert len(manifest["snapshots"]) == 1
    entry = manifest["snapshots"][0]
    assert entry["path"] == "snapshots/live-1.json"
    assert entry["snapshot_at"] == "2026-02-15T01:35:00Z"
    assert entry["state_counts"] == {"completed": 1}


def test_build_manifest_entry_bucket_unknown_and_missing_state(tmp_path, write_snapshot_file):
    snapshot_path = write_snapshot_file(tmp_path)
    payload = {
        "snapshot_at": "2026-02-15T01:30:00Z",
        "sports": {
            "nba": {
                "status": "ok",
                "updated_at": "2026-02-15T01:30:00Z",
                "contests": [{"state": "postponed"}, {}, None],
            }
        },
    }
    entry = export_command._build_manifest_entry(payload, "snapshots/live-1.json", snapshot_path)
    assert entry["contest_counts_by_sport"] == {"nba": 3}
    assert entry["state_counts"] == {"unknown": 3}


def test_build_manifest_entry_empty_contests_list(tmp_path, write_snapshot_file):
    snapshot_path = write_snapshot_file(tmp_path)
    payload = {
        "snapshot_at": "2026-02-15T01:30:00Z",
        "sports": {"nba": {"status": "ok", "updated_at": "2026-02-15T01:30:00Z", "contests": []}},
    }
    entry = export_command._build_manifest_entry(payload, "snapshots/live-1.json", snapshot_path)
    assert entry["contest_counts_by_sport"] == {"nba": 0}
    assert entry["state_counts"] == {}


def test_build_manifest_entry_missing_status_with_error_flag(tmp_path, write_snapshot_file):
    snapshot_path = write_snapshot_file(tmp_path)
    payload = {
        "snapshot_at": "2026-02-15T01:30:00Z",
        "generated_at": "2026-02-15T01:30:05Z",
        "sports": {"nba": {"error": "boom", "contests": []}},
    }
    entry = export_command._build_manifest_entry(payload, "snapshots/live-1.json", snapshot_path)
    assert entry["sports_status"]["nba"]["status"] == "error"
    assert entry["sports_status"]["nba"]["error"] == "boom"
    assert entry["sports_status"]["nba"]["updated_at"] == "2026-02-15T01:30:05Z"


def test_build_manifest_entry_missing_status_without_error_defaults_to_ok(tmp_path, write_snapshot_file):
    snapshot_path = write_snapshot_file(tmp_path)
    payload = {
        "snapshot_at": "2026-02-15T01:30:00Z",
        "generated_at": "2026-02-15T01:30:05Z",
        "sports": {"nba": {"contests": []}},
    }
    entry = export_command._build_manifest_entry(payload, "snapshots/live-1.json", snapshot_path)
    assert entry["sports_status"]["nba"]["status"] == "ok"
    assert "error" not in entry["sports_status"]["nba"]


def test_build_manifest_entry_invalid_status_string_falls_back_to_ok(tmp_path, write_snapshot_file):
    snapshot_path = write_snapshot_file(tmp_path)
    payload = {
        "snapshot_at": "2026-02-15T01:30:00Z",
        "sports": {"nba": {"status": "bogus", "updated_at": "2026-02-15T01:30:00Z", "contests": []}},
    }
    entry = export_command._build_manifest_entry(payload, "snapshots/live-1.json", snapshot_path)
    assert entry["sports_status"]["nba"]["status"] == "ok"


def test_build_manifest_entry_preserves_explicit_stale_status(tmp_path, write_snapshot_file):
    snapshot_path = write_snapshot_file(tmp_path)
    payload = {
        "snapshot_at": "2026-02-15T01:30:00Z",
        "sports": {"nba": {"status": "stale", "updated_at": "2026-02-15T01:30:00Z", "contests": []}},
    }
    entry = export_command._build_manifest_entry(payload, "snapshots/live-1.json", snapshot_path)
    assert entry["sports_status"]["nba"]["status"] == "stale"
