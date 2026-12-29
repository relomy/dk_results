"""``dkcontests --sport-class``: the stored draft groups it passes on, the games it skips and ``--draft-group``."""

import datetime
import sys
from functools import partial

import pytest

from dk_results.cli import dkcontests
from dk_results.domain.sport import NFLShowdownSport
from dk_results.lobby.draft_group_filter import SkippedDraftGroup
from dk_results.lobby.fetch import SportClassContests, load_sport_class_contests
from tests.clock_lock import fixed_clock, local_tz

MORNING = (158540, "2026-12-27 09:30", "BUF @ DEN")
EARLY = (158550, "2026-12-27 16:05", "TEN @ LV")
LATE = (158551, "2026-12-27 16:25", "SF @ KC")
NIGHT = (158560, "2026-12-27 20:15", "AAA @ BBB")


@pytest.fixture(autouse=True)
def _clock_and_settings(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["dkcontests"])
    # Contest starts are read in local time, and ``--date`` below is the Eastern day.
    with local_tz("America/New_York"), fixed_clock(datetime.datetime(2026, 12, 27, 17, 0, tzinfo=datetime.UTC)):
        yield


@pytest.fixture
def load_from_lobby(showdown_group, showdown_contest):
    """The real loader over two eligible games, morning and night, and two that overlap each other.

    The night game has the largest contest.
    """
    upcoming = {
        "DraftGroups": [showdown_group(*game) for game in (MORNING, EARLY, LATE, NIGHT)],
        "Contests": [
            showdown_contest(dk_id, game[0], game[1], entries, game=game[2])
            for dk_id, game, entries in ((1, MORNING, 100), (2, EARLY, 150), (3, LATE, 200), (4, NIGHT, 900))
        ],
    }

    def fetch_lobby(_sport, *, live):
        return [] if live else upcoming

    return partial(load_sport_class_contests, fetch_lobby=fetch_lobby)


def _run(load, *args, stored=frozenset()):
    sys.argv = ["dkcontests", "--sport-class", "NFLShowdown", "--date", "2026-12-27", *args]
    dkcontests.main(stored_draft_groups_reader=lambda _sport: set(stored), load_sport_contests=load)


@pytest.mark.parametrize(
    ("draft_groups", "selected"),
    [
        pytest.param([], 4, id="no-flag"),
        pytest.param([MORNING], 1, id="eligible"),
        pytest.param([LATE], 3, id="skipped"),
        pytest.param([MORNING, LATE], 3, id="repeated"),
    ],
)
def test_draft_group_chooses_only_from_the_named_games(load_from_lobby, capsys, draft_groups, selected):
    _run(load_from_lobby, *(arg for game in draft_groups for arg in ("--draft-group", str(game[0]))))

    assert f"Selected contest:\n  ID: {selected}\n" in capsys.readouterr().out


def test_a_skipped_game_is_listed_with_its_reason_and_marked_when_picked(load_from_lobby, capsys):
    header = "Not tracked (--draft-group chooses only the ones named):\n"
    early = "  dg 158550 (TEN @ LV) 2026-12-27 16:05: overlaps (SF @ KC) dg 158551 at 2026-12-27 16:25"
    late = "  dg 158551 (SF @ KC) 2026-12-27 16:25: overlaps (TEN @ LV) dg 158550 at 2026-12-27 16:05"

    _run(load_from_lobby)
    assert f"{header}{early}\n{late}\nScope:" in capsys.readouterr().out

    _run(load_from_lobby, "--draft-group", "158551")
    assert f"{header}{early}\n{late} (included)\nScope:" in capsys.readouterr().out


def test_a_draft_group_that_is_not_in_the_lobby_is_warned_about(load_from_lobby, capsys):
    with pytest.raises(SystemExit, match=r"^No contests found\.$"):
        _run(load_from_lobby, "--draft-group", "999")

    assert "Warning: draft group 999 is not in the lobby.\n" in capsys.readouterr().out


def test_the_injected_readers_groups_reach_the_load():
    seen = {}

    def fake_load(sport_cls, **kwargs):
        seen.update(kwargs, sport_cls=sport_cls)
        return SportClassContests([], set())

    with pytest.raises(SystemExit, match=r"^No contests found\.$"):
        _run(fake_load, "--draft-group", "5", stored={9})

    assert seen == {"sport_cls": NFLShowdownSport, "stored_draft_groups": {9}, "draft_groups": [5]}


def test_each_skipped_game_is_printed_with_its_reason(capsys):
    skipped = [
        SkippedDraftGroup(158551, datetime.datetime(2026, 12, 27, 16, 25), "(SF @ KC)", "suffix mismatch"),
        SkippedDraftGroup(158552, None, None, "tag <<none>> is not Featured"),
    ]

    with pytest.raises(SystemExit):
        _run(lambda _sport, **_kwargs: SportClassContests([], set(), skipped))

    assert (
        "Not tracked (--draft-group chooses only the ones named):\n"
        "  dg 158551 (SF @ KC) 2026-12-27 16:25: suffix mismatch\n"
        "  dg 158552 <<none>> <<no start>>: tag <<none>> is not Featured\n"
    ) in capsys.readouterr().out
