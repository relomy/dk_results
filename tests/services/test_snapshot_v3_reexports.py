"""The collector's public names."""

from dk_results.services.snapshot_v3 import collector


def test_collector_declares_its_public_names() -> None:
    assert sorted(collector.__all__) == [
        "collect_snapshot",
        "production_sources",
    ]
