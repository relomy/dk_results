"""fetch_contest: the salary file's name and encoding, the standings errors, and the VIP lineups."""

import logging

import pytest

from dk_results.contest_fetch import StandingsUnavailableError, StandsParseError
from dk_results.domain.sport import NBAShowdownSport, NFLSport

_FETCH_LOGGER = "dk_results.contest_fetch"


class _CountingDraftKings:
    """A fake DraftKings port, counting each download."""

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
def counting_dk(fake_dk):
    return _CountingDraftKings(fake_dk)


def _fetch_messages(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records if r.name == _FETCH_LOGGER]


def test_the_salary_file_is_named_by_sport_and_eastern_weekday_and_downloaded_once(tmp_path, counting_dk, make_fetched):
    make_fetched(NFLSport, dk=counting_dk)

    assert counting_dk.salary_files == [str(tmp_path / "DKSalaries_NFL_Saturday.csv")]
    assert counting_dk.standings_downloads == 1


def test_the_showdown_salary_file_is_named_by_its_own_sport_name(tmp_path, counting_dk, make_fetched):
    fetched = make_fetched(NBAShowdownSport, dk=counting_dk)

    assert counting_dk.salary_files == [str(tmp_path / "DKSalaries_NBAShowdown_Saturday.csv")]
    assert fetched.sport is NBAShowdownSport


def test_the_salary_file_is_read_as_utf_8_with_a_byte_order_mark(
    tmp_path, make_fetched, make_contest_row, salary_csv_text
):
    (tmp_path / "DKSalaries_NFL_Saturday.csv").write_bytes(b"\xef\xbb\xbf" + salary_csv_text.encode("utf-8"))

    fetched = make_fetched(contest=make_contest_row(draft_group=None))

    assert "Tom Brady" in {player.name for player in fetched.standings.players.values()}


def test_a_contest_without_a_draft_group_downloads_no_salary_file_and_fetches_no_lineups(
    caplog, tmp_path, counting_dk, make_fetched, make_contest_row, salary_csv_text
):
    (tmp_path / "DKSalaries_NFL_Saturday.csv").write_text(salary_csv_text, encoding="utf-8")

    with caplog.at_level(logging.INFO, logger=_FETCH_LOGGER):
        fetched = make_fetched(dk=counting_dk, contest=make_contest_row(draft_group=None), vips=("UserA",))

    assert counting_dk.salary_files == []
    assert counting_dk.entry_requests == []
    assert (fetched.vip_lineups, fetched.vip_fetch_reason) == ([], "no_draft_group")
    assert _fetch_messages(caplog) == [
        "No draft group found for sport, cannot pull VIP lineups from API.",
        "vip_fetch sport=NFL contest_id=123 requested=1 fetched=0 attempted=false reason=no_draft_group",
    ]


def test_empty_standings_raise_standings_unavailable(caplog, dk_no_standings, make_fetched):
    with (
        caplog.at_level(logging.WARNING, logger=_FETCH_LOGGER),
        pytest.raises(StandingsUnavailableError, match="contest_id=123"),
    ):
        make_fetched(dk=dk_no_standings)

    assert _fetch_messages(caplog) == ["Contest standings download failed or was empty for dk_id=123; skipping."]


def test_a_parse_failure_raises_stands_parse_error_chained_to_its_cause(caplog, make_fetched, make_contest_row):
    # No draft group, so no salary file is downloaded, and none was saved before: the parse cannot read it.
    with caplog.at_level(logging.ERROR, logger=_FETCH_LOGGER), pytest.raises(StandsParseError) as raised:
        make_fetched(contest=make_contest_row(draft_group=None))

    assert isinstance(raised.value.__cause__, FileNotFoundError)
    assert _fetch_messages(caplog) == ["Failed to parse contest standings: sport=NFL contest_id=123"]


def test_the_listed_vips_lineups_are_fetched_with_the_entry_keys_found_in_the_standings(
    caplog, dk_with_vip_entries, make_fetched
):
    with caplog.at_level(logging.INFO, logger=_FETCH_LOGGER):
        fetched = make_fetched(dk=dk_with_vip_entries, vips=("UserA",))

    assert dk_with_vip_entries.entry_requests == [(999, "111")]
    (lineup,) = fetched.vip_lineups
    assert (lineup.user, lineup.entry_key, lineup.rank, lineup.pts) == ("UserA", "111", "1", 120.0)
    assert [(player.pos, player.name, player.stats) for player in lineup.players] == [
        ("RB", "Derrick Henry", "1 RUSH TD, 100YdRush")
    ]
    assert fetched.vip_fetch_reason == "not_applicable"
    assert _fetch_messages(caplog) == [
        "salary_download draft_group=999",
        "vip_fetch sport=NFL contest_id=123 requested=1 fetched=1 attempted=true reason=not_applicable",
    ]


def test_no_listed_vips_fetch_no_lineups(caplog, counting_dk, make_fetched):
    with caplog.at_level(logging.INFO, logger=_FETCH_LOGGER):
        fetched = make_fetched(dk=counting_dk)

    assert counting_dk.entry_requests == []
    assert (fetched.vip_lineups, fetched.vip_fetch_reason) == ([], "empty_vip_set")
    assert _fetch_messages(caplog)[-1] == (
        "vip_fetch sport=NFL contest_id=123 requested=0 fetched=0 attempted=false reason=empty_vip_set"
    )


def test_a_vip_whose_scorecard_fails_leaves_no_lineups(caplog, counting_dk, make_fetched):
    with caplog.at_level(logging.INFO, logger=_FETCH_LOGGER):
        fetched = make_fetched(dk=counting_dk, vips=("UserA",))

    assert counting_dk.entry_requests == ["111"]
    assert (fetched.vip_lineups, fetched.vip_fetch_reason) == ([], "empty_vip_lineups")
    assert _fetch_messages(caplog)[-1] == (
        "vip_fetch sport=NFL contest_id=123 requested=1 fetched=0 attempted=true reason=empty_vip_lineups"
    )


def test_a_failed_vip_lineup_fetch_is_logged_and_leaves_the_contest_without_lineups(
    caplog, dk_track_vip_entries, make_fetched
):
    # UserB has no entry key in the standings, so the fetch reads the leaderboard, which fails.
    with caplog.at_level(logging.INFO, logger=_FETCH_LOGGER):
        fetched = make_fetched(dk=dk_track_vip_entries, vips=("UserB",))

    assert (fetched.vip_lineups, fetched.vip_fetch_reason) == ([], "fetch_error")
    assert int(fetched.contest.dk_id) == 123
    assert _fetch_messages(caplog) == [
        "salary_download draft_group=999",
        "Failed VIP lineup fetch: sport=NFL contest_id=123",
        "vip_fetch sport=NFL contest_id=123 requested=1 fetched=0 attempted=true reason=fetch_error",
    ]
    (error,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert error.exc_info is not None
    assert error.exc_info[0] is NotImplementedError
