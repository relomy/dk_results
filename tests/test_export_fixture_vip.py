import json
from argparse import Namespace

from test_export_fixture_helpers import _fixture_export_v3_envelope

import dk_results.commands.export_fixture as export_command


def test_export_fixture_preserves_missing_vip_entry_key(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(
        export_command,
        "build_snapshot_v3_envelope",
        lambda *_args, **_kwargs: _fixture_export_v3_envelope(
            vip_lineups=[
                {
                    "display_name": "dup_user",
                    "entry_key": None,
                    "slots": [{"slot": "PG", "player_name": "Alpha"}],
                }
            ]
        ),
    )
    out = tmp_path / "vip-ambiguous.json"
    rc = export_command.run_export_fixture(Namespace(sport="NBA", contest_id=1, out=str(out), standings_limit=100))
    payload = json.loads(out.read_text(encoding="utf-8"))
    vip = payload["sports"]["nba"]["contests"][0]["vip_lineups"][0]

    assert rc == 0
    assert vip["entry_key"] is None
