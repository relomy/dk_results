import json
from argparse import Namespace

from test_export_fixture_helpers import _fixture_export_v3_envelope

import dk_results.commands.export_fixture as export_command


def test_standings_is_cashing_derived_from_payout_presence(monkeypatch, tmp_path):
    monkeypatch.setattr(export_command, "load_and_apply_settings", lambda: None)
    monkeypatch.setattr(
        export_command,
        "build_snapshot_v3_envelope",
        lambda *_args, **_kwargs: _fixture_export_v3_envelope(
            standings=[
                {
                    "entry_key": "a",
                    "username": "u1",
                    "rank": 1,
                    "points": 120.0,
                    "pmr": 0.0,
                    "payout_cents": 2500,
                    "is_cashing": True,
                },
                {
                    "entry_key": "b",
                    "username": "u2",
                    "rank": 40,
                    "points": 90.0,
                    "pmr": 2.0,
                    "payout_cents": None,
                    "is_cashing": False,
                },
            ]
        ),
    )
    out = tmp_path / "cashing-rule.json"
    rc = export_command.run_export_fixture(Namespace(sport="NBA", contest_id=1, out=str(out), standings_limit=100))
    payload = json.loads(out.read_text(encoding="utf-8"))
    rows = payload["sports"]["nba"]["contests"][0]["standings"]

    assert rc == 0
    assert rows[0]["payout_cents"] == 2500
    assert rows[0]["is_cashing"] is True
    assert rows[1]["payout_cents"] is None
    assert rows[1]["is_cashing"] is False
