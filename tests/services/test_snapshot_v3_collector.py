"""The collector orchestrator through its injectable seam (fake DraftKings and contest DB)."""

import pytest

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3 import collector
from dk_results.services.snapshot_v3.collector import collect_snapshot
from tests.services.conftest import STANDINGS_HEADER


def test_collect_snapshot_runs_end_to_end_through_injected_fakes(make_sources, make_contest_db, make_dk) -> None:
    sport_cls = collector._sport_choices()["NBA"]
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=8,
        positions_paid=10,
        start_date="2026-01-04",
        entry_fee=5,
        entries=100,
    )
    db = make_contest_db(by_id=row)
    dk = make_dk(standings_rows=[["header"], ["row"]], leaderboard={})

    raw = collect_snapshot(sport="NBA", contest_id=321, sources=make_sources(dk, db)).bundle

    assert raw["sport"] == sport_cls.name
    assert raw["contest"]["contest_id"] == 321
    assert raw["selected_contest_id"] == 321
    assert raw["standings"] == []
    assert raw["truncation"]["applied"] is False
    assert dk.salary_path is not None  # salary download was wired
    assert db.closed is False  # an injected DB is never closed by the collector


@pytest.mark.parametrize(
    ("sport", "sport_name", "draftkings_sport"),
    [("PGAShowdown", "pgashowdown", "GOLF"), ("NFLShowdown", "nflshowdown", "NFL")],
)
def test_collected_draftkings_sport_comes_from_the_sport_class_not_its_name(
    make_sources, make_contest_db, make_dk, sport, sport_name, draftkings_sport
) -> None:
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=8,
        positions_paid=10,
        start_date="2026-01-04",
        entry_fee=5,
        entries=100,
    )
    dk = make_dk(standings_rows=[["header"], ["row"]], leaderboard={})

    raw = collect_snapshot(sport=sport, contest_id=321, sources=make_sources(dk, make_contest_db(by_id=row))).bundle

    assert raw["contest"]["sport"] == sport_name
    assert raw["contest"]["draftkings_sport"] == draftkings_sport


def test_collect_snapshot_raises_when_standings_unavailable(make_sources, make_contest_db, make_dk) -> None:
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=8,
        positions_paid=10,
        start_date="2026-01-04",
        entry_fee=5,
        entries=100,
    )
    db = make_contest_db(by_id=row)
    dk = make_dk(standings_rows=[])  # empty -> unavailable

    with pytest.raises(RuntimeError, match="Contest standings unavailable for contest_id=321"):
        collect_snapshot(sport="NBA", contest_id=321, sources=make_sources(dk, db))


def test_collect_snapshot_no_draft_group_skips_salary_and_vip_fetch(
    tmp_path, make_sources, make_contest_db, make_dk
) -> None:
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=None,
        positions_paid=10,
        start_date="2026-01-04",
        entry_fee=5,
        entries=100,
    )
    db = make_contest_db(by_id=row)
    # A listed VIP with a fetchable entry: only the missing draft group keeps its lineup from being fetched.
    dk = make_dk(
        standings_rows=[STANDINGS_HEADER, ["1", "e1", "vipuser", "0", "12.5", ""]],
        scorecards={"e1": [{"displayName": "Player A", "rosterPosition": "PG", "score": "12.5"}]},
        leaderboard={},
    )
    # The sources' clock is Sunday in New York; without a draft group the salary file is read, not downloaded.
    (tmp_path / "DKSalaries_NBA_Sunday.csv").write_text(
        "Position,Name+ID,Name,ID,Roster Position,Salary,Game Info,TeamAbbrev,AvgPointsPerGame\n",
        encoding="utf-8",
    )

    raw = collect_snapshot(sport="NBA", contest_id=321, sources=make_sources(dk, db, vips=["vipuser"])).bundle

    assert raw["contest"]["draft_group"] is None
    assert raw["vip_lineups"] == []
    assert dk.salary_path is None  # download_salary_csv was never called
    assert dk.draftables_requests == []  # no draft group, no draftables read
    assert dk.entry_requests == []  # no draft group, no VIP lineup fetch


def test_collect_snapshot_called_directly_returns_collected_snapshot(make_sources, make_contest_db, make_dk) -> None:
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=8,
        positions_paid=10,
        start_date="2026-01-04",
        entry_fee=5,
        entries=100,
    )
    sources = make_sources(make_dk(), make_contest_db(by_id=row))

    snapshot = collect_snapshot(sport="nba", contest_id=321, sources=sources)

    assert snapshot.bundle["sport"] == "NBA"
    assert snapshot.bundle["selected_contest_id"] == 321
    assert snapshot.bundle["selection_reason"] == {
        "mode": "explicit_id",
        "criteria": {"contest_id": "321"},
        "tie_breakers": ["entry_fee desc", "entries desc", "start_date desc", "dk_id desc"],
        "selected_from_candidate_count": 0,
    }
    assert snapshot.bundle["standings"] == []
