"""SportProcessor.write: the sheet, the cash status and the bonus announcements, each isolated."""

import logging
import re
import sqlite3
from types import SimpleNamespace

import pytest

from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NFLShowdownSport, NFLSport
from dk_results.domain.user import User
from dk_results.persistence.contestdatabase import VipCashStatus

_WRITER_LOGGER = "dk_results.sport_processor"
_HENRY_BONUS = "🏈 NFL — Derrick Henry (0.0%) recorded a 100+ yard rushing game (+3 pts) (VIPs: UserA)"


def _writer_messages(caplog) -> list[str]:
    """The writer's log lines, with the unclocked ``elapsed_ms`` normalized."""
    return [
        re.sub(r"elapsed_ms=\d+", "elapsed_ms=<ms>", r.getMessage()) for r in caplog.records if r.name == _WRITER_LOGGER
    ]


class _BrokenSheet:
    """A sheet whose every write fails."""

    def __getattr__(self, _name):
        def fail(*_args, **_kwargs):
            raise RuntimeError("sheet down")

        return fail


class _RecordingSender:
    def __init__(self):
        self.messages: list[str] = []

    def send_message(self, message: str) -> None:
        self.messages.append(message)


def test_write_puts_player_stats_only_rows_on_the_sheet_and_skips_blank_users(
    monkeypatch, live_contest_db, fake_sheet, make_sport_processor, make_fetched
):
    observed = {}
    monkeypatch.setattr(
        type(make_sport_processor(live_contest_db, vips=[])),
        "_write_train_info",
        lambda self, sheet, results: observed.update(users=len(results.users)),
    )
    processor = make_sport_processor(live_contest_db, vips=[], sheet=fake_sheet)

    processor.write(make_fetched())

    # Player-only standings row should update ownership/fpts, so Tom Brady appears in player output.
    assert any(row[1] == "Tom Brady" for row in fake_sheet.players)
    # Blank core row should not create phantom users.
    assert observed["users"] == 1


def test_write_persists_cash_line_and_vip_status(live_contest_db, make_sport_processor, make_fetched):
    processor = make_sport_processor(live_contest_db, vips=["UserA"])

    processor.write(make_fetched(vips=("UserA",)))

    assert live_contest_db.cash_lines[123] == (1, 120.0)
    assert live_contest_db.vip_statuses[123] == [VipCashStatus(vip_name="UserA", rank=1, points=120.0)]


def test_write_sheet_non_cashing_block_excludes_rows_tied_inside_the_cash_line(
    live_contest_db, dk_tied_at_top, capturing_sheet, make_sport_processor, make_fetched, make_contest_row
):
    processor = make_sport_processor(live_contest_db, vips=[], sheet=capturing_sheet)

    processor.write(make_fetched(dk=dk_tied_at_top, contest=make_contest_row(positions_paid=2)))

    assert capturing_sheet.non_cashing_info == [
        ["Non-Cashing Info", ""],
        ["Users not cashing", 1],
        ["Avg PMR Remaining", 30.0],
        ["Top 10 Own% Remaining", ""],
        ["Derrick Henry", 1.0],
    ]


def test_write_persists_none_cash_line_when_positions_paid_missing(
    live_contest_db, make_sport_processor, make_fetched, make_contest_row
):
    processor = make_sport_processor(live_contest_db, vips=["UserA"])

    processor.write(make_fetched(vips=("UserA",), contest=make_contest_row(positions_paid=None)))

    assert live_contest_db.cash_lines[123] == (None, None)
    # A VIP rank means nothing without a cash line to compare it against, so no
    # rows should be persisted until the cash line itself is known.
    assert live_contest_db.vip_statuses[123] == []


def test_write_logs_the_sheet_events_on_the_happy_path(
    caplog, live_contest_db, dk_with_vip_entries, make_sport_processor, make_fetched
):
    fetched = make_fetched(dk=dk_with_vip_entries, vips=("UserA",))
    processor = make_sport_processor(live_contest_db, vips=["UserA"], nolineups=False)

    with caplog.at_level(logging.INFO, logger=_WRITER_LOGGER):
        processor.write(fetched)

    assert _writer_messages(caplog) == [
        "Skipping optimal lineup for NFL",
        "sheet_write_players sport=NFL",
        "min_cash_pts sport=NFL pts=120",
        "vip_detection sport=NFL contest_id=123 requested=1 found=1 attempted=true reason=not_applicable",
        "vip_sheet_write sport=NFL contest_id=123 lineups=1 written=true elapsed_ms=<ms> reason=not_applicable",
        "train_summary total_users=1 salary_limit=40000 users_above_salary=1",
    ]


@pytest.mark.parametrize(
    ("dk_fixture", "vips", "reason"),
    [
        ("fake_dk", (), "empty_vip_lineups"),
        ("fake_dk", ("UserA",), "empty_vip_lineups"),
        ("dk_track_vip_entries", ("UserB",), "fetch_error"),
    ],
)
def test_write_without_vip_lineups_logs_why_none_were_written(
    request, caplog, live_contest_db, fake_sheet, make_sport_processor, make_fetched, dk_fixture, vips, reason
):
    fetched = make_fetched(dk=request.getfixturevalue(dk_fixture), vips=vips)
    processor = make_sport_processor(live_contest_db, vips=list(vips), sheet=fake_sheet)

    with caplog.at_level(logging.INFO, logger=_WRITER_LOGGER):
        processor.write(fetched)

    (sheet_write,) = [m for m in _writer_messages(caplog) if m.startswith("vip_sheet_write ")]
    assert sheet_write == (
        f"vip_sheet_write sport=NFL contest_id=123 lineups=0 written=false elapsed_ms=<ms> reason={reason}"
    )


def test_a_failed_vip_lineup_fetch_still_writes_the_sheet(
    live_contest_db, dk_track_vip_entries, fake_sheet, make_sport_processor, make_fetched
):
    fetched = make_fetched(dk=dk_track_vip_entries, vips=("UserB",))
    processor = make_sport_processor(live_contest_db, vips=["UserB"], sheet=fake_sheet)

    processor.write(fetched)

    assert fetched.vip_lineups == []
    assert [row[1] for row in fake_sheet.players if row[1] == "Tom Brady"] == ["Tom Brady"]
    assert live_contest_db.cash_lines[123] == (1, 120.0)


def test_write_with_no_draft_group_logs_that_no_lineups_were_written(
    caplog, live_contest_db, make_sport_processor, make_fetched, make_contest_row, salary_csv_text, tmp_path
):
    # No draft group, so the salary file is not downloaded: pre-seed it so the standings still parse.
    (tmp_path / "DKSalaries_NFL_Saturday.csv").write_text(salary_csv_text, encoding="utf-8")
    fetched = make_fetched(vips=("UserA",), contest=make_contest_row(draft_group=None))
    processor = make_sport_processor(live_contest_db, vips=["UserA"])

    with caplog.at_level(logging.INFO, logger=_WRITER_LOGGER):
        processor.write(fetched)

    (sheet_write,) = [m for m in _writer_messages(caplog) if m.startswith("vip_sheet_write ")]
    assert sheet_write == (
        "vip_sheet_write sport=NFL contest_id=123 lineups=0 written=false elapsed_ms=<ms> reason=no_draft_group"
    )


def test_write_announces_bonuses_when_a_bonus_sender_is_configured(
    live_contest_db, dk_with_vip_entries, make_sport_processor, make_fetched
):
    sender = _RecordingSender()
    fetched = make_fetched(dk=dk_with_vip_entries, vips=("UserA",))

    make_sport_processor(live_contest_db, vips=["UserA"], bonus_sender=sender).write(fetched)

    assert sender.messages == [_HENRY_BONUS]


def test_write_announces_nothing_without_vip_lineups(live_contest_db, make_sport_processor, make_fetched):
    sender = _RecordingSender()

    make_sport_processor(live_contest_db, vips=[], bonus_sender=sender).write(make_fetched())

    assert sender.messages == []


def test_write_logs_a_bonus_announcement_db_failure_with_its_traceback(
    monkeypatch, caplog, live_contest_db, dk_with_vip_entries, make_sport_processor, make_fetched
):
    def _locked(**_kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr("dk_results.sport_processor.announce_vip_bonuses", _locked)
    fetched = make_fetched(dk=dk_with_vip_entries, vips=("UserA",))

    with caplog.at_level(logging.ERROR, logger=_WRITER_LOGGER):
        make_sport_processor(live_contest_db, vips=["UserA"], bonus_sender=_RecordingSender()).write(fetched)

    (error,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error.getMessage() == "bonuses_write failed sport=NFL"
    assert isinstance(error.exc_info, tuple)
    assert error.exc_info[0] is sqlite3.OperationalError


def test_a_failing_sheet_still_persists_the_cash_status_and_announces_bonuses(
    caplog, live_contest_db, dk_with_vip_entries, make_sport_processor, make_fetched
):
    sender = _RecordingSender()
    fetched = make_fetched(dk=dk_with_vip_entries, vips=("UserA",))
    processor = make_sport_processor(
        live_contest_db, vips=["UserA"], bonus_sender=sender, sheet_factory=lambda _sport: _BrokenSheet()
    )

    with caplog.at_level(logging.ERROR, logger=_WRITER_LOGGER):
        processor.write(fetched)

    assert live_contest_db.cash_lines[123] == (1, 120.0)
    assert sender.messages == [_HENRY_BONUS]
    (error,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error.getMessage() == "sheet_write failed sport=NFL"
    assert error.exc_info is not None
    assert error.exc_info[0] is RuntimeError


def test_a_failing_cash_status_write_still_writes_the_sheet(
    caplog, live_contest_db, fake_sheet, make_sport_processor, make_fetched
):
    def _fail(*_args):
        raise sqlite3.OperationalError("database is locked")

    live_contest_db.persist_standings_cash_snapshot = _fail
    processor = make_sport_processor(live_contest_db, vips=[], sheet=fake_sheet)

    with caplog.at_level(logging.ERROR, logger=_WRITER_LOGGER):
        processor.write(make_fetched())

    assert any(row[1] == "Tom Brady" for row in fake_sheet.players)
    (error,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error.getMessage() == "cash_status_write failed sport=NFL"


def test_a_keyboard_interrupt_propagates_out_of_write(live_contest_db, make_sport_processor, make_fetched):
    class _InterruptedSheet:
        def __getattr__(self, _name):
            def interrupt(*_args, **_kwargs):
                raise KeyboardInterrupt

            return interrupt

    processor = make_sport_processor(live_contest_db, vips=[], sheet_factory=lambda _sport: _InterruptedSheet())

    with pytest.raises(KeyboardInterrupt):
        processor.write(make_fetched())


def test_write_logs_one_debug_line_for_all_train_clusters(
    monkeypatch, caplog, live_contest_db, fake_sheet, make_sport_processor, make_standings
):
    clusters = {
        1: SimpleNamespace(user_count=5, rank=1, points=101.5, pmr=1.5, lineup=None),
        2: SimpleNamespace(user_count=3, rank=2, points=102.5, pmr=1.5, lineup=None),
        3: SimpleNamespace(user_count=2, rank=3, points=103.5, pmr=1.5, lineup=None),
    }

    class _Finder:
        def __init__(self, _users):
            pass

        def get_total_users(self):
            return 10

        def get_total_users_above_salary(self, _limit):
            return 10

        def get_users_above_salary_spent(self, _limit):
            return dict(clusters)

    monkeypatch.setattr("dk_results.sport_processor.TrainFinder", _Finder)
    processor = make_sport_processor(live_contest_db, vips=[], sheet=fake_sheet)

    with caplog.at_level(logging.DEBUG):
        processor._write_train_info(fake_sheet, make_standings(users=[User(1, "e1", "one", "20", 100.0, "")]))

    debug = [r.getMessage() for r in caplog.records if r.levelno == logging.DEBUG]
    assert debug == ["train_clusters top=5:101.5:1.5,3:102.5:1.5,2:103.5:1.5"]


def _optimizer_returning(picks=(), error=None):
    class _Optimizer:
        def __init__(self, *_args, **_kwargs):
            pass

        def get_optimal_lineup(self):
            if error:
                raise error
            return list(picks)

    return _Optimizer


def test_optimal_lineup_logs_one_debug_line_for_all_player_events(
    monkeypatch, caplog, live_contest_db, fake_sheet, make_sport_processor, make_standings
):
    def _pick(slot, name, event):
        player = SimpleNamespace(name=name, salary=1, fpts=2.0, value=1.5, ownership=3.0, game_info=event)
        return SimpleNamespace(slot=slot, player=player, salary=1, points=2.0, value=1.5)

    monkeypatch.setattr(
        "dk_results.sport_processor._load_optimizer",
        lambda: _optimizer_returning([_pick("QB", "A", "X@Y"), _pick("RB", "B", "Z@W")]),
    )
    processor = make_sport_processor(live_contest_db, vips=[], nolineups=True)

    with caplog.at_level(logging.DEBUG):
        processor._maybe_write_optimal_lineup(
            sheet=fake_sheet, results=make_standings(), sport_cls=NFLSport, sport_name="NFL"
        )

    assert [r for r in caplog.records if r.levelno >= logging.INFO] == []
    assert caplog.messages[-1] == "top_player_detail sport=NFL events=A (X@Y); B (Z@W)"


def test_optimal_lineup_failure_is_logged_once_with_traceback(
    monkeypatch, caplog, live_contest_db, fake_sheet, make_sport_processor, make_standings
):
    monkeypatch.setattr(
        "dk_results.sport_processor._load_optimizer",
        lambda: _optimizer_returning(error=RuntimeError("solver exploded")),
    )
    processor = make_sport_processor(live_contest_db, vips=[], nolineups=True)

    with caplog.at_level(logging.ERROR):
        processor._maybe_write_optimal_lineup(
            sheet=fake_sheet, results=make_standings(), sport_cls=NFLSport, sport_name="NFL"
        )

    (error,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error.getMessage() == "Error in optimal lineup: sport=NFL"
    assert error.exc_info is not None
    assert error.exc_info[0] is RuntimeError


class _OptimalLineupSheet:
    """A sheet that records the optimal-lineup block it is handed."""

    def __init__(self):
        self.optimal_lineup = None

    def add_optimal_lineup(self, rows):
        self.optimal_lineup = rows


def _showdown_results():
    """A real NFL Showdown pool: each person listed for CPT (1.5x price) and FLEX, base points on the FLEX row."""
    header = [
        "Position",
        "Name + ID",
        "Name",
        "ID",
        "Roster Position",
        "Salary",
        "Game Info",
        "TeamAbbrev",
        "AvgPoints",
    ]
    stats_header = ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup", "", "Player"]
    stats_header += ["Roster Position", "%Drafted", "FPTS"]
    people = [
        ("Ace", 8400, "25.5", "50.00%"),
        ("Bee", 7200, "20.43", "40.00%"),
        ("Cal", 6000, "18", "30.00%"),
        ("Dee", 5000, "15.1", "20.00%"),
        ("Eli", 4000, "11", "10.00%"),
        ("Fay", 3000, "9.5", "5.00%"),
        ("Gus", 9000, "2", "1.00%"),
    ]
    salary_rows, standings_rows = [header], [stats_header]
    for index, (name, flex_salary, fpts, drafted) in enumerate(people):
        for slot, salary in (("CPT", flex_salary * 3 // 2), ("FLEX", flex_salary)):
            salary_rows.append(
                ["WR", f"{name} ({index}{slot})", name, f"{index}{slot}", slot, str(salary), "Final", "AAA", "10"]
            )
        lead = ["1", "1", "VIP", "0", "100", ""] if index == 0 else [""] * 6
        standings_rows.append([*lead, "", name, "FLEX", drafted, fpts])
    return parse_contest_standings(NFLShowdownSport, salary_rows, standings_rows)


def test_showdown_optimal_lineup_row_shows_the_captain_price_and_multiplied_points(
    live_contest_db, make_sport_processor
):
    sheet = _OptimalLineupSheet()
    processor = make_sport_processor(live_contest_db, vips=[], nolineups=True)

    processor._maybe_write_optimal_lineup(
        sheet=sheet, results=_showdown_results(), sport_cls=NFLShowdownSport, sport_name="NFLShowdown"
    )

    assert sheet.optimal_lineup == [
        ["Pos", "Name", "Salary", "Pts", "Value", "Own%"],
        ["CPT", "Ace", 12600, 38.25, 38.25 / 12.6, 0.5],
        ["FLEX", "Bee", 7200, 20.43, 20.43 / 7.2, 0.4],
        ["FLEX", "Cal", 6000, 18.0, 3.0, 0.3],
        ["FLEX", "Dee", 5000, 15.1, 15.1 / 5, 0.2],
        ["FLEX", "Eli", 4000, 11.0, 2.75, 0.1],
        ["FLEX", "Fay", 3000, 9.5, 9.5 / 3, 0.05],
    ]
