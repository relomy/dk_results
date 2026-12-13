from dk_results.domain.sport import NFLSport
from dk_results.sheets import no_sheet
from dk_results.sheets.no_sheet import NoSheet, sheet_for_sport


def test_sheet_for_sport_without_lineup_range_is_no_sheet():
    assert isinstance(sheet_for_sport("NBAShowdown"), NoSheet)


def test_sheet_for_sport_with_lineup_range_builds_the_sheet_service(monkeypatch):
    built = []
    monkeypatch.setattr(no_sheet, "build_dfs_sheet_service", lambda sport: built.append(sport) or "service")

    assert sheet_for_sport("NBA") == "service"
    assert built == ["NBA"]


def test_sport_without_sheet_is_still_selected(tmp_path, live_contest_db, make_sport_processor):
    class _NoSheetNFL(NFLSport):
        lineup_range = None

    processor = make_sport_processor(live_contest_db, vips=["UserA"], sheet=NoSheet(), salary_dir=str(tmp_path))

    assert processor.run("NFL", _NoSheetNFL) == 123
