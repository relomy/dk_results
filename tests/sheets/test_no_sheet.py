import logging
import re

from dk_results.domain.sport import NBAShowdownSport, iter_sports
from dk_results.sheets.no_sheet import NoSheet
from dk_results.sheets.sheets_service import sheet_for_sport
from tests.conftest import _FakeDraftKings
from tests.test_vip_lineups import _scorecard_entry, _scorecard_response


def test_every_sport_with_a_tab_has_a_lineup_range_and_none_without_does():
    for sport_cls in iter_sports():
        assert (sport_cls.sheet_name is not None) == (sport_cls.lineup_range is not None), sport_cls.name


def test_sports_without_a_tab():
    assert {s.name for s in iter_sports() if s.sheet_name is None} == {"NBAShowdown", "SOCShowdown"}


def test_sheet_for_sport_without_sheet_name_is_no_sheet_and_never_builds():
    def builder(_tab):
        raise AssertionError("must not build")

    assert isinstance(sheet_for_sport("NBAShowdown", builder), NoSheet)
    assert isinstance(sheet_for_sport("SOCShowdown", builder), NoSheet)


def test_no_sheet_reports_vip_lineups_as_not_written():
    assert NoSheet().write_vip_lineups([{"user": "vipA"}]) is False


def test_sheet_for_sport_with_sheet_name_builds_that_tab():
    built = []

    def builder(tab):
        built.append(tab)
        return "service"

    assert sheet_for_sport("NBA", builder) == "service"
    assert built == ["NBA"]


class _DkServingOneScorecard(_FakeDraftKings):
    """Serves one VIP Scorecard, so the run reaches the sheet write with a real lineup."""

    def __init__(self):
        self.entry_requests: list[tuple[int, str]] = []

    def get_entry(self, draft_group, entry_key, *, timeout=None, session=None):
        self.entry_requests.append((draft_group, entry_key))
        return _scorecard_response(_scorecard_entry(display_name="Tom Brady", roster_position="QB"))


def _elapsed_ms_normalized(message: str) -> str:
    # elapsed_ms comes from time.perf_counter, which SportProcessor does not inject.
    return re.sub(r"elapsed_ms=\d+", "elapsed_ms=<ms>", message)


def test_sport_without_sheet_is_selected_persisted_and_writes_nothing(
    tmp_path, live_contest_db, make_sport_processor, caplog
):
    dk = _DkServingOneScorecard()

    def real_factory(sport):
        def builder(_tab):
            raise AssertionError("a sport with no tab must not build a sheet service")

        return sheet_for_sport(sport, builder)

    processor = make_sport_processor(
        live_contest_db, vips=["UserA"], dk=dk, sheet_factory=real_factory, salary_dir=str(tmp_path)
    )

    with caplog.at_level(logging.INFO):
        assert processor.run("NBAShowdown", NBAShowdownSport) == 123

    assert dk.entry_requests == [(999, "111")]
    assert live_contest_db.cash_lines == {123: (1, 120.0)}
    writes = [_elapsed_ms_normalized(r.message) for r in caplog.records if r.message.startswith("vip_sheet_write ")]
    assert writes == [
        "vip_sheet_write sport=NBAShowdown contest_id=123 lineups=1 written=false elapsed_ms=<ms> reason=no_sheet"
    ]
