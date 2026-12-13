import logging

from dk_results.domain.sport import NBAShowdownSport, iter_sports
from dk_results.sheets.no_sheet import NoSheet
from dk_results.sheets.sheets_service import sheet_for_sport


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


class _FakeVipLineup:
    def to_dict(self) -> dict:
        return {
            "user": "UserA",
            "entry_key": "ek1",
            "rank": "1",
            "pts": "1",
            "pmr": "0",
            "total_salary": 0,
            "players": [],
        }


def test_sport_without_sheet_is_selected_persisted_and_writes_nothing(
    monkeypatch, tmp_path, live_contest_db, make_sport_processor, caplog
):
    monkeypatch.setattr("dk_results.sport_processor.fetch_vip_lineups", lambda *_a, **_kw: [_FakeVipLineup()])

    def real_factory(sport):
        def builder(_tab):
            raise AssertionError("a sport with no tab must not build a sheet service")

        return sheet_for_sport(sport, builder)

    processor = make_sport_processor(
        live_contest_db, vips=["UserA"], sheet_factory=real_factory, salary_dir=str(tmp_path)
    )

    with caplog.at_level(logging.INFO):
        assert processor.run("NBAShowdown", NBAShowdownSport) == 123

    assert live_contest_db.cash_lines
    writes = [r.message for r in caplog.records if r.message.startswith("vip_sheet_write ")]
    assert len(writes) == 1
    assert "written=false" in writes[0].lower()
    assert "reason=no_sheet" in writes[0]
