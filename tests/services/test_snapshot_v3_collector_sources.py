"""``collect_snapshot`` driven through ``SnapshotSources``: fakes and values, no patching.

The standings parser and the VIP lineup fetcher run for real over what the fake DraftKings client serves.
"""

import datetime
from collections.abc import Callable

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3.collector import collect_snapshot
from dk_results.services.snapshot_v3.ports import SnapshotSources

_ROW = ContestRow(
    dk_id=321,
    name="NBA $5 Double Up",
    draft_group=8,
    positions_paid=1,
    start_date="2026-01-04T19:00:00",
    entry_fee=5,
    entries=2,
)


def _clock(iso: str) -> Callable[[], datetime.datetime]:
    return lambda: datetime.datetime.fromisoformat(iso)


@pytest.mark.parametrize(
    ("now", "weekday"),
    [
        ("2026-10-04T17:00:00+00:00", "Sunday"),
        ("2026-10-05T03:30:00+00:00", "Sunday"),  # 23:30 in New York
        ("2026-10-05T04:30:00+00:00", "Monday"),  # 00:30 in New York
    ],
)
def test_the_clock_names_the_salary_file_in_the_salary_dir_for_its_new_york_weekday(
    tmp_path, make_dk, make_contest_db, now, weekday
) -> None:
    dk = make_dk()
    sources = SnapshotSources(
        dk=dk, contest_db=make_contest_db(by_id=_ROW), now=_clock(now), salary_dir=tmp_path, vips=[]
    )

    collect_snapshot(sport="NBA", contest_id=321, sources=sources)

    assert dk.salary_path == str(tmp_path / f"DKSalaries_NBA_{weekday}.csv")


_STANDINGS_ROWS = [
    ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"],
    ["1", "e1", "vipuser", "0", "12.5", ""],
    ["2", "e2", "rival", "0", "10.0", ""],
]
_SCORECARD = {"displayName": "Player A", "rosterPosition": "PG", "score": "12.5", "draftableId": 7}


@pytest.mark.parametrize(
    ("vips", "expected"),
    [(["vipuser"], [("vipuser", "e1", ["Player A"])]), ([], [])],
    ids=["vip_listed", "no_vips"],
)
def test_the_vip_list_value_picks_whose_lineups_are_fetched(tmp_path, make_dk, make_contest_db, vips, expected) -> None:
    dk = make_dk(standings_rows=_STANDINGS_ROWS, scorecards={"e1": [_SCORECARD]})
    sources = SnapshotSources(
        dk=dk,
        contest_db=make_contest_db(by_id=_ROW),
        now=_clock("2026-10-04T17:00:00+00:00"),
        salary_dir=tmp_path,
        vips=vips,
    )

    bundle = collect_snapshot(sport="NBA", contest_id=321, sources=sources).bundle

    assert [
        (lineup["display_name"], lineup["entry_key"], [player["player_name"] for player in lineup["players_live"]])
        for lineup in bundle["vip_lineups"]
    ] == expected
