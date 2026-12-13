"""fetch_contest: the salary file's name and encoding, the standings errors, and the VIP lineups."""

import logging

import pytest

from dk_results.contest_fetch import StandingsUnavailableError, StandsParseError
from dk_results.domain.sport import NBAShowdownSport, NFLSport
from dk_results.vip_lineups import VipLineup


class _CountingDraftKings:
    """The conftest fake, counting each download."""

    def __init__(self, base):
        self._base = base
        self.salary_files: list[str] = []
        self.standings_downloads = 0
        self.entry_requests: list[str] = []

    def download_salary_csv(self, sport, draft_group, filename):
        self.salary_files.append(filename)
        self._base.download_salary_csv(sport, draft_group, filename)

    def download_contest_rows(self, *args, **kwargs):
        self.standings_downloads += 1
        return self._base.download_contest_rows(*args, **kwargs)

    def get_leaderboard(self, *_args, **_kwargs):
        raise AssertionError("no VIP is listed, so the leaderboard is not read")

    def get_entry(self, draft_group, entry_key, **_kwargs):
        self.entry_requests.append(entry_key)
        raise RuntimeError("scorecard unavailable")

    def clone_auth_to(self, target_session):
        pass


@pytest.fixture
def counting_dk():
    from tests.conftest import _FakeDraftKings

    return _CountingDraftKings(_FakeDraftKings())


def test_the_salary_file_is_named_by_sport_and_eastern_weekday_and_downloaded_once(tmp_path, counting_dk, make_fetched):
    make_fetched(NFLSport, dk=counting_dk)

    assert counting_dk.salary_files == [str(tmp_path / "DKSalaries_NFL_Saturday.csv")]
    assert counting_dk.standings_downloads == 1


def test_the_showdown_salary_file_is_named_by_its_own_sport_name(tmp_path, counting_dk, make_fetched):
    make_fetched(NBAShowdownSport, dk=counting_dk)

    assert counting_dk.salary_files == [str(tmp_path / "DKSalaries_NBAShowdown_Saturday.csv")]


def test_the_salary_file_is_read_as_utf_8_with_a_byte_order_mark(
    tmp_path, make_fetched, make_contest_row, salary_csv_text
):
    (tmp_path / "DKSalaries_NFL_Saturday.csv").write_bytes(b"\xef\xbb\xbf" + salary_csv_text.encode("utf-8"))

    fetched = make_fetched(contest=make_contest_row(draft_group=None))

    assert "Tom Brady" in {player.name for player in fetched.standings.players.values()}


def test_a_contest_without_a_draft_group_downloads_no_salary_file_and_fetches_no_lineups(
    tmp_path, counting_dk, make_fetched, make_contest_row, salary_csv_text
):
    (tmp_path / "DKSalaries_NFL_Saturday.csv").write_text(salary_csv_text, encoding="utf-8")

    fetched = make_fetched(dk=counting_dk, contest=make_contest_row(draft_group=None), vips=("UserA",))

    assert counting_dk.salary_files == []
    assert counting_dk.entry_requests == []
    assert fetched.vip_lineups == []


def test_empty_standings_raise_standings_unavailable(caplog, dk_no_standings, make_fetched):
    with caplog.at_level(logging.WARNING), pytest.raises(StandingsUnavailableError, match="contest_id=123"):
        make_fetched(dk=dk_no_standings)

    assert "Contest standings download failed or was empty for dk_id=123" in caplog.text


def test_a_parse_failure_raises_stands_parse_error_chained_to_its_cause(monkeypatch, caplog, make_fetched):
    def _boom(*_args, **_kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("dk_results.contest_fetch.parse_contest_standings", _boom)

    with caplog.at_level(logging.ERROR), pytest.raises(StandsParseError) as raised:
        make_fetched()

    assert str(raised.value.__cause__) == "boom"
    assert "Failed to parse contest standings: sport=NFL contest_id=123" in caplog.text


def test_the_listed_vips_lineups_are_fetched_with_the_entry_keys_found_in_the_standings(
    monkeypatch, counting_dk, make_fetched
):
    lineup = VipLineup(user="UserA", rank="1", pts=120.0, pmr="0", entry_key="111", total_salary=0)
    seen: dict = {}

    def _fetch_vip_lineups(contest_id, draft_group, _dk, **kwargs):
        seen.update(contest_id=contest_id, draft_group=draft_group, **kwargs)
        return [lineup]

    monkeypatch.setattr("dk_results.contest_fetch.fetch_vip_lineups", _fetch_vip_lineups)

    fetched = make_fetched(dk=counting_dk, vips=("UserA",))

    assert fetched.vip_lineups == [lineup]
    assert (seen["contest_id"], seen["draft_group"], seen["vips"]) == (123, 999, ["UserA"])
    assert seen["vip_entries"]["UserA"]["entry_key"] == "111"
