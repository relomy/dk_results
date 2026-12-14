import datetime
import pathlib

import pytest

from tests.clock_lock import fixed_clock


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


@pytest.fixture(name="canonical_contest_seed")
def canonical_contest_seed_fixture():
    return _canonical_contest_seed


@pytest.fixture(name="fixture_export_v3_envelope")
def fixture_export_v3_envelope_fixture():
    return _fixture_export_v3_envelope


@pytest.fixture(name="write_snapshot_file")
def write_snapshot_file_fixture():
    return _write_snapshot_file


@pytest.fixture(autouse=True)
def _frozen_clock():
    """The export commands read the clock once, for the production sources they open."""
    with fixed_clock(datetime.datetime(2026, 2, 14, 10, 0, tzinfo=datetime.UTC)):
        yield
