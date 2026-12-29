"""``find_new_double_ups`` and sport-class mode on NFL Showdown lobbies: started games and smaller contests."""

import datetime

import pytest
import requests
from requests.cookies import RequestsCookieJar

from dk_results.cli.find_new_double_ups import process_sport
from dk_results.domain.sport import NFLShowdownSport, NFLSport
from dk_results.lobby.draft_group_filter import SkippedDraftGroup
from dk_results.lobby.fetch import load_sport_class_contests
from dk_results.persistence.contestdatabase import ContestDatabase

BUF_DEN = (158540, "2026-12-25 16:30", "BUF @ DEN")
TEN_LV = (158550, "2026-12-27 16:05", "TEN @ LV")
SF_KC = (158551, "2026-12-27 16:25", "SF @ KC")


@pytest.fixture
def db():
    database = ContestDatabase(":memory:")
    yield database
    database.close()


@pytest.fixture
def lobby(monkeypatch):
    """Serve the upcoming and live NFL lobbies; ``lobby.urls`` lists the requests."""

    class Lobby:
        def __init__(self):
            self.upcoming = {"Contests": [], "DraftGroups": []}
            self.live = []
            self.urls = []
            self.cookies = []

        def get(self, url, *, cookies=None, **_kwargs):
            self.urls.append(url)
            self.cookies.append(cookies)
            response = requests.Response()
            response.status_code = 200
            payload = self.live if "getlivecontests" in url else self.upcoming
            response.json = lambda **_kw: payload
            return response

    fake = Lobby()
    monkeypatch.setattr("dk_results.lobby.fetch.requests.get", fake.get)
    monkeypatch.setattr(requests.Session, "get", lambda _self, url, **kwargs: fake.get(url, **kwargs))
    return fake


def _stored_ids(db):
    return [row[0] for row in db.conn.execute("SELECT dk_id FROM contests ORDER BY dk_id")]


def _run(db):
    process_sport("NFLShowdown", {"NFLShowdown": NFLShowdownSport}, db, None)
    return _stored_ids(db)


@pytest.fixture
def buf_den(lobby, showdown_group, showdown_contest):
    """Put BUF @ DEN in the upcoming lobby with ``(id, entries, overrides)`` contests."""
    dg, start, game = BUF_DEN

    def build(*contests):
        lobby.upcoming = {
            "Contests": [
                showdown_contest(dk_id, dg, start, entries, game=game, **overrides)
                for dk_id, entries, overrides in contests
            ],
            "DraftGroups": [showdown_group(dg, start, game, featured=False)],
        }

    return build


def test_every_contest_of_at_least_125_entries_is_added_without_a_fallback(db, buf_den):
    buf_den((1, 137, {}), (2, 125, {"fee": 50}), (3, 124, {}))

    assert _run(db) == [1, 2]


def test_a_game_without_one_gets_only_its_largest_smaller_contest(db, buf_den):
    buf_den((1, 45, {"fee": 50}), (2, 91, {}), (3, 68, {}))

    assert _run(db) == [2]


@pytest.mark.parametrize(
    ("contest", "expected"),
    [
        pytest.param((1, 50, {}), [1], id="50-entries"),
        pytest.param((1, 49, {}), [], id="49-entries"),
        pytest.param((1, 91, {"fee": 24}), [], id="fee-below-25"),
        pytest.param((1, 91, {"fee": 51}), [], id="fee-above-50"),
        pytest.param((1, 91, {"max_entries_per_user": 2}), [], id="multi-entry"),
    ],
)
def test_fallback_limits(db, buf_den, contest, expected):
    buf_den(contest)

    assert _run(db) == expected


def test_no_second_fallback_after_the_first_one_fills_and_leaves_the_lobby(db, buf_den):
    buf_den((1, 91, {}), (2, 68, {}))
    assert _run(db) == [1]

    buf_den((2, 68, {}))
    assert _run(db) == [1]


def test_a_larger_contest_posted_after_the_fallback_is_still_added(db, buf_den):
    buf_den((1, 91, {}))
    _run(db)

    buf_den((1, 91, {}), (2, 137, {}))
    assert _run(db) == [1, 2]


def test_a_draft_group_stored_only_under_another_sport_still_gets_a_fallback(db, buf_den, lobby):
    buf_den((1, 91, {}), (2, 137, {}))
    db.ensure_schema()
    db.conn.execute(
        "INSERT INTO contests (dk_id, sport, name, start_date, draft_group, total_prizes, entries, entry_fee,"
        " entry_count, max_entry_count) VALUES (9, 'NFL', 'x', '2026-12-25 16:30:00', 158540, 1, 1, 1, 1, 1)"
    )
    lobby.upcoming["Contests"].pop()

    assert _run(db) == [1, 9]


@pytest.fixture
def sunday_after_0405(lobby, showdown_group, showdown_contest):
    """4:06 PM: TEN @ LV has started and is only in the live lobby; SF @ KC is still upcoming."""
    sf_dg, sf_start, sf_game = SF_KC
    lv_dg, lv_start, lv_game = TEN_LV
    lobby.upcoming = {
        "Contests": [showdown_contest(1, sf_dg, sf_start, 137, game=sf_game)],
        "DraftGroups": [showdown_group(sf_dg, sf_start, sf_game)],
    }
    lobby.live = [showdown_contest(2, lv_dg, lv_start, 16, game=lv_game)]
    return lobby


def test_process_sport_skips_a_game_whose_overlapping_game_has_started(db, sunday_after_0405):
    assert _run(db) == []

    sunday_after_0405.live = []
    assert _run(db) == [1]  # the live lobby is what kept it out


def test_sport_class_mode_skips_a_game_whose_overlapping_game_has_started(sunday_after_0405):
    assert load_sport_class_contests(NFLShowdownSport).contests == []

    sunday_after_0405.live = []
    assert [c["id"] for c in load_sport_class_contests(NFLShowdownSport).contests] == [1]


def test_live_lobby_is_read_after_the_upcoming_one_and_only_for_showdowns(db, lobby):
    process_sport("NFL", {"NFL": NFLSport}, db, None)
    assert lobby.urls == ["https://www.draftkings.com/lobby/getcontests?sport=NFL"]

    lobby.urls.clear()
    _run(db)
    assert lobby.urls == [
        "https://www.draftkings.com/lobby/getcontests?sport=NFL",
        "https://www.draftkings.com/lobby/getlivecontests?sport=NFL",
    ]


def test_live_lobby_read_sends_no_cookies(db, lobby):
    cookies = RequestsCookieJar()
    cookies.set("session", "abc")

    process_sport("NFLShowdown", {"NFLShowdown": NFLShowdownSport}, db, None, lobby_cookies=cookies)

    assert [url.partition("lobby/")[2] for url in lobby.urls] == [
        "getcontests?sport=NFL",
        "getlivecontests?sport=NFL",
    ]
    assert lobby.cookies == [cookies, None]


def test_sport_class_mode_lists_a_skipped_game_with_its_reason_and_can_still_pick_it(sunday_after_0405):
    result = load_sport_class_contests(NFLShowdownSport)
    assert result.contests == []
    assert result.skipped == [
        SkippedDraftGroup(
            SF_KC[0],
            datetime.datetime(2026, 12, 27, 16, 25),
            "(SF @ KC)",
            "overlaps (TEN @ LV) dg 158550 at 2026-12-27 16:05",
        )
    ]

    picked = load_sport_class_contests(NFLShowdownSport, include_draft_groups=[SF_KC[0]])
    assert [c["id"] for c in picked.contests] == [1]


def test_sport_class_mode_reads_stored_groups_like_the_scheduled_job(lobby, showdown_group, showdown_contest):
    """Two Featured night games overlap; the later one is skipped only once the earlier has started and is tracked."""
    early = (158560, "2026-12-27 20:15", "AAA @ BBB")
    late = (158561, "2026-12-27 20:20", "CCC @ DDD")
    lobby.upcoming = {
        "Contests": [showdown_contest(2, late[0], late[1], 137, game=late[2])],
        "DraftGroups": [showdown_group(late[0], late[1], late[2])],
    }
    lobby.live = [showdown_contest(1, early[0], early[1], 16, game=early[2])]

    assert [c["id"] for c in load_sport_class_contests(NFLShowdownSport).contests] == [2]
    tracked = load_sport_class_contests(NFLShowdownSport, stored_draft_groups={early[0]})
    assert tracked.contests == []
    assert tracked.skipped == [
        SkippedDraftGroup(
            late[0],
            datetime.datetime(2026, 12, 27, 20, 20),
            "(CCC @ DDD)",
            "overlaps (AAA @ BBB) dg 158560 at 2026-12-27 20:15; started and already tracked",
        )
    ]
