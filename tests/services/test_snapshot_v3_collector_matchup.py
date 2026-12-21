"""players[].matchup from draftables through the injectable seam."""

import logging
from collections.abc import Sequence

from dk_results.persistence.contestdatabase import ContestRow
from dk_results.services.snapshot_v3 import collector
from dk_results.services.snapshot_v3.collector import collect_snapshot
from tests.domain.draftables_payloads import cfb_payload, golf_payload


def _collect_players(make_sources, make_contest_db, *, sport, salary_rows, dk) -> Sequence[dict]:
    dk.salary_rows = salary_rows
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=154161,
        positions_paid=10,
        start_date="2026-10-03",
        entry_fee=5,
        entries=100,
        contest_state="live",
    )
    bundle = collect_snapshot(sport=sport, contest_id=321, sources=make_sources(dk, make_contest_db(by_id=row)))
    return bundle.players


def test_players_get_opponent_from_draftables_before_during_and_after_their_game(
    make_sources, make_contest_db, make_dk, salary_row, by_name
) -> None:
    dk = make_dk(draftables=cfb_payload())
    salary_rows = [
        salary_row("Kamario Taylor", "MSST", "Final", "44324334"),
        salary_row("Keelon Russell", "BAMA", "Final", "44324318"),
        salary_row("Jamal Roberts", "MIZZ", "In-Progress", "44324599"),
        salary_row("Jadan Baugh", "UF", "UF@MIZZ 10/03/2026 03:30PM ET", "44324584"),
    ]

    rows = by_name(_collect_players(make_sources, make_contest_db, sport="CFB", salary_rows=salary_rows, dk=dk))

    assert rows["Kamario Taylor"]["matchup"] == "vs. BAMA"
    assert rows["Keelon Russell"]["matchup"] == "at MSST"
    assert rows["Jamal Roberts"]["matchup"] == "vs. UF"
    assert rows["Jadan Baugh"]["matchup"] == "at MIZZ"
    assert rows["Kamario Taylor"]["game_status"] == "Final"  # game_status is unchanged
    assert all(row["matchup"] != row["game_status"] for row in rows.values())
    assert dk.draftables_requests == [154161]  # one draftables request for the sport


def test_golf_players_have_no_matchup(make_sources, make_contest_db, make_dk, salary_row) -> None:
    dk = make_dk(draftables=golf_payload())
    salary_rows = [
        salary_row("Benjamin James", "Golf", "Bank of Utah Championship", "44384982"),
        salary_row("Jackson Koivun", "Golf", "In-Progress", "44384983"),
    ]

    rows = _collect_players(make_sources, make_contest_db, sport="GOLF", salary_rows=salary_rows, dk=dk)

    assert [row["name"] for row in rows] == ["Benjamin James", "Jackson Koivun"]
    assert all("matchup" not in row for row in rows)


def test_player_missing_from_draftables_has_no_matchup(
    make_sources, make_contest_db, make_dk, salary_row, by_name
) -> None:
    dk = make_dk(draftables=cfb_payload())
    salary_rows = [
        salary_row("Kamario Taylor", "MSST", "Final", "44324334"),
        salary_row("Not In Payload", "MSST", "Final", "99999999"),
        salary_row("No Salary ID", "MSST", "Final", None),
    ]

    rows = by_name(_collect_players(make_sources, make_contest_db, sport="CFB", salary_rows=salary_rows, dk=dk))

    assert rows["Kamario Taylor"]["matchup"] == "vs. BAMA"
    assert "matchup" not in rows["Not In Payload"]
    assert "matchup" not in rows["No Salary ID"]


def test_player_on_neither_competition_team_has_no_matchup(make_sources, make_contest_db, make_dk, salary_row) -> None:
    payload = cfb_payload()
    payload["draftables"][2]["teamAbbreviation"] = "UGA"  # 44324334
    dk = make_dk(draftables=payload)
    salary_rows = [salary_row("Kamario Taylor", "UGA", "Final", "44324334")]

    rows = _collect_players(make_sources, make_contest_db, sport="CFB", salary_rows=salary_rows, dk=dk)

    assert "matchup" not in rows[0]


def _fail_http():
    import requests

    return requests.HTTPError("503 Server Error")


def _fail_validation():
    return {"draftables": [{"draftableId": 1}], "competitions": []}  # missing required fields


def test_failed_draftables_read_logs_one_warning_and_snapshot_still_builds(
    make_sources, caplog, make_contest_db, make_dk, salary_row
) -> None:
    salary_rows = [
        salary_row("Kamario Taylor", "MSST", "Final", "44324334"),
        salary_row("Jadan Baugh", "UF", "UF@MIZZ 10/03/2026 03:30PM ET", "44324584"),
    ]
    cases = [make_dk(draftables_error=_fail_http()), make_dk(draftables=_fail_validation())]

    for dk in cases:
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger=collector.logger.name):
            rows = _collect_players(make_sources, make_contest_db, sport="CFB", salary_rows=salary_rows, dk=dk)

        assert [row["name"] for row in rows] == ["Jadan Baugh", "Kamario Taylor"]
        assert all("matchup" not in row for row in rows)
        warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "draftables" in warnings[0].getMessage()
        assert dk.draftables_requests == [154161]


def _collect_bundle(make_sources, make_contest_db, dk):
    row = ContestRow(
        dk_id=321,
        name="Contest",
        draft_group=154161,
        positions_paid=10,
        start_date="2026-10-03",
        entry_fee=5,
        entries=100,
        contest_state="live",
    )
    return collect_snapshot(sport="CFB", contest_id=321, sources=make_sources(dk, make_contest_db(by_id=row)))


def test_bundle_games_come_from_the_same_draftables_read(make_sources, make_contest_db, make_dk) -> None:
    dk = make_dk(draftables=cfb_payload())

    bundle = _collect_bundle(make_sources, make_contest_db, dk)

    assert [(g.competition_id, g.away, g.home, g.state, g.start_time.isoformat()) for g in bundle.games] == [
        (6182213, "BAMA", "MSST", "final", "2026-10-03T16:00:00+00:00"),
        (6182214, "UF", "MIZZ", "live", "2026-10-03T19:30:00+00:00"),
    ]
    assert dk.draftables_requests == [154161]


def test_failed_draftables_read_gives_no_games(make_sources, make_contest_db, make_dk) -> None:
    dk = make_dk(draftables_error=RuntimeError("boom"))

    assert _collect_bundle(make_sources, make_contest_db, dk).games == ()
