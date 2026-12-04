import json
import pathlib
from argparse import Namespace

import dk_results.commands.export_fixture as export_command
from dk_results.services.json_stable import to_stable_json


def _canonical_contest_seed(*, contest_id: int | str, name: str = "Contest", sport: str = "nba") -> dict:
    return {
        "contest_id": contest_id,
        "name": name,
        "sport": sport,
        "contest_type": "classic",
        "start_time": "2026-02-14T10:00:00Z",
        "state": "live",
        "entry_fee_cents": 1000,
        "prize_pool_cents": 250000,
        "currency": "USD",
        "max_entries": 1000,
        "max_entries_per_user": 1,
        "is_primary": True,
    }


def _write_snapshot_file(tmp_path, name: str = "snap.json") -> pathlib.Path:
    path = tmp_path / name
    path.write_text("{}", encoding="utf-8")
    return path


def _fixture_export_v3_envelope(*, vip_lineups=None, standings=None):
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
                "contests": [
                    {
                        **_canonical_contest_seed(contest_id="1", name="NBA contest", sport="nba"),
                        "contest_key": "nba:1",
                        "vip_lineups": vip_lineups or [],
                        "standings": standings or [],
                    }
                ],
            }
        },
    }


def test_run_export_fixture_emits_envelope_and_contract_sections(monkeypatch, tmp_path):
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
                    "players": [{"name": "A"}, {"name": "B"}],
                    "primary_contest": {
                        "contest_id": "188080404",
                        "contest_key": "nba:188080404",
                        "selection_reason": {"mode": "explicit_id"},
                        "selected_at": "2026-02-14T10:00:00Z",
                    },
                    "contests": [
                        {
                            **_canonical_contest_seed(contest_id="188080404", name="NBA Single Entry", sport="nba"),
                            "contest_key": "nba:188080404",
                        }
                    ],
                }
            },
        },
    )

    out = tmp_path / "single-envelope.json"
    rc = export_command.run_export_fixture(
        Namespace(
            sport="NBA",
            contest_id=188080404,
            out=str(out),
            standings_limit=100,
        )
    )

    payload = json.loads(out.read_text(encoding="utf-8"))
    sport = payload["sports"]["nba"]
    contest = sport["contests"][0]

    assert rc == 0
    assert payload["schema_version"] == 3
    assert payload["generated_at"].endswith("Z")
    assert payload["snapshot_at"].endswith("Z")
    assert set(sport.keys()) == {
        "status",
        "updated_at",
        "primary_contest",
        "players",
        "contests",
    }
    assert sport["status"] == "ok"
    assert sport["primary_contest"]["contest_id"] == "188080404"
    assert isinstance(sport["primary_contest"]["selection_reason"], dict)
    assert contest["contest_id"] == "188080404"
    required_canonical_fields = {
        "contest_id": str,
        "contest_key": str,
        "name": str,
        "sport": str,
        "contest_type": str,
        "start_time": str,
        "state": str,
        "entry_fee_cents": int,
        "prize_pool_cents": int,
        "currency": str,
        "max_entries": int,
        "max_entries_per_user": int,
    }
    for field_name, expected_type in required_canonical_fields.items():
        assert field_name in contest
        assert contest[field_name] is not None
        assert type(contest[field_name]) is expected_type
    assert contest["entry_fee_cents"] == 1000
    assert sport["primary_contest"]["contest_key"] == contest["contest_key"]


def test_run_publish_snapshot_writes_latest_and_manifest(tmp_path):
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
                        "contests": [{"state": "live"}, {"state": "completed"}],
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
    rc = export_command.run_publish_snapshot(args)

    latest = json.loads((root / "latest.json").read_text(encoding="utf-8"))
    manifest = json.loads((root / "manifest" / "2026-02-15.json").read_text(encoding="utf-8"))

    assert rc == 0
    assert latest["latest_snapshot_path"] == "snapshots/live-1.json"
    assert latest["manifest_today_path"] == "manifest/2026-02-15.json"
    assert latest["manifest_yesterday_path"] == "manifest/2026-02-14.json"
    assert latest["available_sports"] == ["nba"]
    assert manifest["manifest_version"] == 1
    assert manifest["date_utc"] == "2026-02-15"
    assert len(manifest["snapshots"]) == 1
    entry = manifest["snapshots"][0]
    assert entry["snapshot_at"] == "2026-02-15T01:30:00Z"
    assert entry["path"] == "snapshots/live-1.json"
    assert entry["sports_present"] == ["nba"]
    assert entry["contest_counts_by_sport"] == {"nba": 2}
    assert entry["state_counts"] == {"completed": 1, "live": 1}
    assert entry["sports_status"]["nba"]["status"] == "ok"

    rc_second = export_command.run_publish_snapshot(args)
    manifest_second = json.loads((root / "manifest" / "2026-02-15.json").read_text(encoding="utf-8"))
    assert rc_second == 0
    assert len(manifest_second["snapshots"]) == 1


def test_vip_lineups_support_user_and_players_shape(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(
        export_command,
        "build_snapshot_v3_envelope",
        lambda *_args, **_kwargs: _fixture_export_v3_envelope(
            vip_lineups=[
                {
                    "display_name": "vip_user",
                    "entry_key": "777",
                    "slots": [{"slot": "PG", "player_name": "Alpha"}, {"slot": "SG", "player_name": "Beta"}],
                    "live": {
                        "current_rank": 5,
                        "pmr": 0.0,
                        "is_cashing": True,
                        "payout_cents": 1500,
                    },
                }
            ]
        ),
    )
    out = tmp_path / "vip-shape.json"
    rc = export_command.run_export_fixture(Namespace(sport="NBA", contest_id=1, out=str(out), standings_limit=100))
    payload = json.loads(out.read_text(encoding="utf-8"))
    vip = payload["sports"]["nba"]["contests"][0]["vip_lineups"][0]

    assert rc == 0
    assert vip["display_name"] == "vip_user"
    assert vip["entry_key"] == "777"
    assert vip["slots"][0]["slot"] == "PG"
    assert vip["slots"][0]["player_name"] == "Alpha"
    assert vip["slots"][1]["slot"] == "SG"
    assert vip["slots"][1]["player_name"] == "Beta"
    assert isinstance(vip["live"]["pmr"], float)
    assert isinstance(vip["live"]["current_rank"], int)
    assert vip["live"]["is_cashing"] is True
    assert vip["live"]["payout_cents"] == 1500


def test_vip_lineups_export_players_live_typed_fields(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(
        export_command,
        "build_snapshot_v3_envelope",
        lambda *_args, **_kwargs: _fixture_export_v3_envelope(
            vip_lineups=[
                {
                    "display_name": "vip_user",
                    "entry_key": "777",
                    "players_live": [
                        {
                            "slot": "PG",
                            "player_name": "Javon Small",
                            "game_status": "In Progress",
                            "ownership_pct": 84.67,
                            "salary": 3500,
                            "points": 7.25,
                            "value": 2.07,
                            "rt_projection": 21.11,
                            "time_remaining_display": "38.02",
                            "time_remaining_minutes": 38.02,
                            "stats_text": "1 REB, 1 STL, 4 PTS",
                        },
                        {
                            "slot": "C",
                            "player_name": "LOCKED 🔒",
                        },
                    ],
                }
            ]
        ),
    )
    out = tmp_path / "vip-players-live.json"
    rc = export_command.run_export_fixture(Namespace(sport="NBA", contest_id=1, out=str(out), standings_limit=100))
    payload = json.loads(out.read_text(encoding="utf-8"))
    vip = payload["sports"]["nba"]["contests"][0]["vip_lineups"][0]

    assert rc == 0
    assert len(vip["players_live"]) == 2
    row0 = vip["players_live"][0]
    assert row0["slot"] == "PG"
    assert row0["player_name"] == "Javon Small"
    assert row0["game_status"] == "In Progress"
    assert row0["ownership_pct"] == 84.67
    assert row0["salary"] == 3500
    assert row0["points"] == 7.25
    assert row0["value"] == 2.07
    assert row0["rt_projection"] == 21.11
    assert row0["time_remaining_display"] == "38.02"
    assert row0["time_remaining_minutes"] == 38.02
    assert row0["stats_text"] == "1 REB, 1 STL, 4 PTS"

    row1 = vip["players_live"][1]
    assert row1["slot"] == "C"
    assert row1["player_name"] == "LOCKED 🔒"
    assert "game_status" not in row1
    assert "ownership_pct" not in row1
