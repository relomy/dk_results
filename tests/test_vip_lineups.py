from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest
import requests

import dk_results.vip_lineups as vip_mod
from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.player import Player
from dk_results.domain.slot_listings import SlotListings
from dk_results.domain.sport import NBAShowdownSport
from dk_results.vip_lineups import (
    VipLineup,
    VipPlayer,
    _parse_scorecard,
    build_vip_entries,
    fetch_vip_lineups,
    load_vips,
)

# PyYAML raises RecursionError from about 470 brackets under pytest (CPython 3.13); 1000 leaves a 2x margin.
_DEEP = 1000

# ── Fixtures ──────────────────────────────────────────────────────────────────


def _scorecard_entry(
    *,
    display_name: str = "Player A",
    roster_position: str = "RB",
    score: Any = "10.5",
    percent_drafted: Any = 50,
    rt_proj: Any = "12.0",
    pregame_proj: Any = "11.0",
    value_icon: str = "",
    time_remaining: str = "Q4 2:00",
    stats: str = "10 car, 80 yds",
    salary: Any = None,
) -> dict[str, Any]:
    return {
        "displayName": display_name,
        "rosterPosition": roster_position,
        "score": score,
        "percentDrafted": percent_drafted,
        "timeRemaining": time_remaining,
        "statsDescription": stats,
        "salary": salary,
        "projection": {
            "realTimeProjection": rt_proj,
            "pregameProjection": pregame_proj,
            "valueIcon": value_icon,
        },
    }


def _scorecard_response(*scorecards: dict[str, Any]) -> dict[str, Any]:
    return {"entries": [{"roster": {"scorecards": list(scorecards)}}]}


class _FakeHttp:
    def __init__(
        self,
        leaderboard: dict[str, Any] | None = None,
        scorecard: dict[str, Any] | None = None,
        raise_on_entry: Exception | None = None,
    ):
        self._lb = leaderboard or {"leaderBoard": []}
        self._sc = scorecard or {"entries": []}
        self._raise = raise_on_entry

    def get_leaderboard(self, contest_id: int, *, timeout: int | None = None) -> dict[str, Any]:
        return self._lb

    def get_entry(
        self, draft_group: int, entry_key: str, *, timeout: int | None = None, session=None
    ) -> dict[str, Any]:
        if self._raise is not None:
            raise self._raise
        return self._sc

    def clone_auth_to(self, target_session) -> None:
        pass

    def get_entries(
        self,
        draft_group: int,
        entry_keys: Sequence[str],
        *,
        timeout: int | None = None,
        session: requests.Session | None = None,
    ) -> dict[str, Any]:
        raise AssertionError("single requests only")


def _listings(name: str, roster_position: str, salary: int) -> SlotListings:
    """A classic salary file listing one player."""
    return SlotListings.from_players([Player(name, roster_position, roster_position, salary, "Final", "NE")])


NO_LISTINGS = SlotListings()


# ── VIP slot salary from the slot listings ────────────────────────────────────


def _fetch_single_lineup(scorecard: dict[str, Any], slot_listings: SlotListings) -> VipLineup:
    http = _FakeHttp(scorecard=_scorecard_response(scorecard))
    (lineup,) = fetch_vip_lineups(1, 2, http, vip_entries={"Alice": {"entry_key": "ek1"}}, slot_listings=slot_listings)
    return lineup


@pytest.mark.parametrize(("slot", "salary"), [("CPT", 9000), ("UTIL", 6000)])
def test_fetch_vip_lineups_prices_a_showdown_slot_from_its_own_listing(showdown_slot_listings, slot, salary):
    lineup = _fetch_single_lineup(_scorecard_entry(roster_position=slot, salary=1), showdown_slot_listings)

    assert lineup.players[0].salary == salary
    assert lineup.total_salary == salary


def test_fetch_vip_lineups_matches_an_accented_scorecard_name_to_its_listing():
    lineup = _fetch_single_lineup(
        _scorecard_entry(display_name="José Ramírez", roster_position="UTIL"), _listings("Jose Ramirez", "UTIL", 5500)
    )

    assert lineup.players[0].salary == 5500


def test_fetch_vip_lineups_keeps_the_scorecard_salary_of_an_unlisted_name():
    lineup = _fetch_single_lineup(
        _scorecard_entry(display_name="Unknown Player", salary=5000), _listings("Tom Brady", "QB", 7000)
    )

    assert lineup.players[0].salary == 5000


# ── load_vips ─────────────────────────────────────────────────────────────────


def test_load_vips_reads_yaml(tmp_path, monkeypatch):
    (tmp_path / "vips.yaml").write_text("- Alice\n- Bob\n", encoding="utf-8")
    monkeypatch.setattr(vip_mod, "repo_file", lambda *parts: tmp_path.joinpath(*parts))
    assert load_vips() == ["Alice", "Bob"]


def _point_at(monkeypatch, path):
    monkeypatch.setattr(vip_mod, "repo_file", lambda *_parts: path)


def test_load_vips_missing_file_is_silent_empty(tmp_path, monkeypatch, caplog):
    _point_at(monkeypatch, tmp_path / "vips.yaml")
    caplog.set_level(logging.WARNING)
    assert load_vips() == []
    assert caplog.messages == []


def test_load_vips_directory_is_silent_empty(tmp_path, monkeypatch, caplog):
    (tmp_path / "vips.yaml").mkdir()
    _point_at(monkeypatch, tmp_path / "vips.yaml")
    caplog.set_level(logging.WARNING)
    assert load_vips() == []
    assert caplog.messages == []


def test_load_vips_fifo_is_silent_empty_and_never_opened(tmp_path, monkeypatch, caplog):
    path = tmp_path / "vips.yaml"
    os.mkfifo(path)
    _point_at(monkeypatch, path)

    def fail_open(*_args, **_kwargs):
        pytest.fail("FIFO must not be opened")

    monkeypatch.setattr("builtins.open", fail_open)
    caplog.set_level(logging.WARNING)
    assert load_vips() == []
    assert caplog.messages == []


def test_load_vips_non_list_yaml_warns_once(tmp_path, monkeypatch, caplog):
    path = tmp_path / "vips.yaml"
    path.write_text("not_a_list: true\n", encoding="utf-8")
    _point_at(monkeypatch, path)
    caplog.set_level(logging.WARNING)
    assert load_vips() == []
    assert caplog.messages == [f"vips.yaml at {path} did not contain a list; treating as empty."]


@pytest.mark.parametrize(
    ("content", "error"),
    [
        (b"bad: yaml: :", 'mapping values are not allowed here\n  in "{path}", line 1, column 10'),
        (b"\xff\xfe\x00bad", "'utf-8' codec can't decode byte 0xff in position 0: invalid start byte"),
        (b"!!bool foo", "'foo'"),
        (b"!!timestamp abc", "'NoneType' object has no attribute 'groupdict'"),
        (b"[" * _DEEP, "maximum recursion depth exceeded"),
    ],
    ids=["bad-yaml", "undecodable", "bool-tag", "timestamp-tag", "deep-nesting"],
)
def test_load_vips_read_or_parse_error_warns_once_with_path_and_error(tmp_path, monkeypatch, caplog, content, error):
    path = tmp_path / "vips.yaml"
    path.write_bytes(content)
    _point_at(monkeypatch, path)
    caplog.set_level(logging.WARNING)
    assert load_vips() == []
    expected = f"Failed to load vips.yaml from {path}: {error.format(path=path)}; proceeding with empty VIP list."
    assert caplog.messages == [expected]


def test_load_vips_strips_whitespace(tmp_path, monkeypatch):
    (tmp_path / "vips.yaml").write_text("- '  Alice  '\n- Bob\n", encoding="utf-8")
    monkeypatch.setattr(vip_mod, "repo_file", lambda *parts: tmp_path.joinpath(*parts))
    assert load_vips() == ["Alice", "Bob"]


# ── build_vip_entries ─────────────────────────────────────────────────────────


def _vip_user(name, player_id, pmr="", rank="", pts=""):
    return SimpleNamespace(name=name, player_id=player_id, pmr=pmr, rank=rank, pts=pts)


def test_build_vip_entries_basic():
    vip_list = [_vip_user("Alice", "ek1", pmr="5", rank="1", pts="300")]
    entries = build_vip_entries(vip_list)
    assert entries == {"Alice": {"entry_key": "ek1", "pmr": "5", "rank": "1", "pts": "300"}}


def test_build_vip_entries_skips_missing_name_or_id():
    vip_list = [
        _vip_user("", "ek1"),
        _vip_user("Alice", ""),
        _vip_user("Bob", "ek2"),
    ]
    entries = build_vip_entries(vip_list)
    assert list(entries.keys()) == ["Bob"]


# ── _parse_scorecard ──────────────────────────────────────────────────────────


def test_parse_scorecard_basic():
    sc = _scorecard_response(_scorecard_entry(score="10.5", percent_drafted=50))
    players, total = _parse_scorecard(sc, NO_LISTINGS)
    assert len(players) == 1
    p = players[0]
    assert p.name == "Player A"
    assert p.pts == 10.5
    assert p.ownership == 0.5
    assert total == 0


def test_parse_scorecard_uses_slot_listing_salary():
    sc = _scorecard_response(_scorecard_entry(score="20", percent_drafted=30))
    players, total = _parse_scorecard(sc, _listings("Player A", "RB", 6000))
    assert players[0].salary == 6000
    assert total == 6000
    assert players[0].value == 20.0 / 6.0


def test_parse_scorecard_uses_inline_salary_when_no_map():
    sc = _scorecard_response(_scorecard_entry(score="10", percent_drafted=50, salary=5000))
    players, total = _parse_scorecard(sc, NO_LISTINGS)
    assert players[0].salary == 5000
    assert total == 5000


def test_parse_scorecard_locked_player():
    sc = _scorecard_response({"rosterPosition": "FLEX", "projection": {}})
    players, _ = _parse_scorecard(sc, NO_LISTINGS)
    assert players[0].name == "LOCKED 🔒"


def test_parse_scorecard_no_entries_returns_empty():
    players, total = _parse_scorecard({"entries": []}, NO_LISTINGS)
    assert players == []
    assert total == 0


def test_parse_scorecard_invalid_score_value_clears_value():
    sc = _scorecard_response(_scorecard_entry(score="bad", rt_proj="bad"))
    players, _ = _parse_scorecard(sc, _listings("Player A", "RB", 4000))
    assert players[0].pts == "bad"
    assert players[0].value == ""
    assert players[0].rt_proj == "bad"


def test_parse_scorecard_rt_proj_none_becomes_empty():
    sc = _scorecard_response(_scorecard_entry(rt_proj=None))
    players, _ = _parse_scorecard(sc, NO_LISTINGS)
    assert players[0].rt_proj == ""


# ── fetch_vip_lineups — entry path ────────────────────────────────────────────


def test_fetch_vip_lineups_entry_path_returns_typed_lineup():
    sc = _scorecard_response(_scorecard_entry(score="15", percent_drafted=40))
    http = _FakeHttp(scorecard=sc)
    result = fetch_vip_lineups(
        1,
        2,
        http,
        vip_entries={"Alice": {"entry_key": "ek1", "pmr": "5", "rank": "1", "pts": "300"}},
        slot_listings=NO_LISTINGS,
    )
    assert len(result) == 1
    lineup = result[0]
    assert isinstance(lineup, VipLineup)
    assert lineup.user == "Alice"
    assert lineup.entry_key == "ek1"
    assert len(lineup.players) == 1
    assert isinstance(lineup.players[0], VipPlayer)


def test_fetch_vip_lineups_skips_empty_entry_key():
    http = _FakeHttp()
    result = fetch_vip_lineups(1, 2, http, vip_entries={"Alice": {"entry_key": ""}}, slot_listings=NO_LISTINGS)
    assert result == []


def test_fetch_vip_lineups_with_nothing_to_fetch_logs_nothing(caplog):
    http = _FakeHttp()
    with caplog.at_level(logging.DEBUG):
        result = fetch_vip_lineups(1, 2, http, vip_entries={"Alice": {"entry_key": ""}}, slot_listings=NO_LISTINGS)
    assert result == []
    assert "No VIP entries found to fetch." not in caplog.messages


def test_fetch_vip_lineups_no_roster_data_excluded():
    http = _FakeHttp(scorecard={"entries": []})
    result = fetch_vip_lineups(
        1,
        2,
        http,
        vip_entries={"Alice": {"entry_key": "ek1"}},
        slot_listings=NO_LISTINGS,
    )
    assert result == []


def test_fetch_vip_lineups_worker_exception_swallowed(caplog):
    http = _FakeHttp(raise_on_entry=RuntimeError("network error"))
    with caplog.at_level(logging.ERROR):
        result = fetch_vip_lineups(
            1,
            2,
            http,
            vip_entries={"Alice": {"entry_key": "ek1"}},
            slot_listings=NO_LISTINGS,
        )
    assert result == []
    (record,) = caplog.records
    assert record.levelno == logging.ERROR
    assert record.getMessage() == "Failed fetching lineup for Alice: network error"
    assert record.exc_info is None


# ── fetch_vip_lineups — leaderboard path ─────────────────────────────────────


def test_fetch_vip_lineups_entry_path_lineup_pts_is_numeric():
    sc = _scorecard_response(_scorecard_entry(score="15", percent_drafted=40))
    http = _FakeHttp(scorecard=sc)
    result = fetch_vip_lineups(
        1,
        2,
        http,
        vip_entries={"Alice": {"entry_key": "ek1", "pmr": "5", "rank": "1", "pts": "300"}},
        slot_listings=NO_LISTINGS,
    )
    assert result[0].pts == 300.0


def test_fetch_vip_lineups_leaderboard_path_filters_by_vip_set():
    lb = {
        "leaderBoard": [
            {"userName": "Alice", "entryKey": "ek1", "rank": "1", "fantasyPoints": "300", "timeRemaining": "0"},
            {"userName": "Carol", "entryKey": "ek2", "rank": "2", "fantasyPoints": "280", "timeRemaining": "0"},
        ]
    }
    sc = _scorecard_response(_scorecard_entry())
    http = _FakeHttp(leaderboard=lb, scorecard=sc)
    result = fetch_vip_lineups(1, 2, http, vips=["Alice"], slot_listings=NO_LISTINGS)
    assert len(result) == 1
    assert result[0].user == "Alice"


def test_fetch_vip_lineups_no_matching_vips_returns_empty():
    lb = {"leaderBoard": [{"userName": "Carol", "entryKey": "ek2"}]}
    http = _FakeHttp(leaderboard=lb)
    result = fetch_vip_lineups(1, 2, http, vips=["Alice"], slot_listings=NO_LISTINGS)
    assert result == []


# ── VipLineup.to_dict ─────────────────────────────────────────────────────────


def test_vip_lineup_to_dict_shape():
    player = VipPlayer(
        pos="RB",
        name="Tom Brady",
        pts="20.5",
        salary=7000,
        value="2.93",
        ownership=0.5,
        rt_proj="22.0",
        pregame_proj="18.0",
        time_status="In Progress",
        value_icon="fire",
        stats="10 car",
    )
    lineup = VipLineup(
        user="Alice",
        rank="1",
        pts="300",
        pmr="5",
        entry_key="ek1",
        total_salary=7000,
        players=[player],
    )
    d = lineup.to_dict()
    assert d["user"] == "Alice"
    assert d["entry_key"] == "ek1"
    assert d["salary"] == 7000
    assert len(d["players"]) == 1
    p = d["players"][0]
    assert p["name"] == "Tom Brady"
    assert p["rtProj"] == "22.0"
    assert p["valueIcon"] == "fire"
    assert p["timeStatus"] == "In Progress"


def test_fetch_does_not_log_per_user_found(caplog):
    import logging

    sc = _scorecard_response(_scorecard_entry(score="15", percent_drafted=40))
    http = _FakeHttp(scorecard=sc)
    with caplog.at_level(logging.DEBUG, logger="dk_results.vip_lineups"):
        fetch_vip_lineups(
            1,
            2,
            http,
            vip_entries={"Alice": {"entry_key": "ek1", "pmr": "5", "rank": "1", "pts": "300"}},
            slot_listings=NO_LISTINGS,
        )
    assert not any("Found VIP lineup for user" in r.message for r in caplog.records)
    assert any("vip_lineups_fetch" in r.message for r in caplog.records)


def test_vip_player_to_dict_none_salary_becomes_empty_string():
    player = VipPlayer(
        pos="QB",
        name="LOCKED 🔒",
        pts="0",
        salary=None,
        value="",
        ownership="",
        rt_proj="",
        pregame_proj="",
        time_status="",
        value_icon="",
        stats="",
    )
    assert player.to_dict()["salary"] == ""


def test_vip_captain_slot_publishes_multiplied_points_while_the_slot_player_holds_base_points():
    salary = [
        ["Position", "Name + ID", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"],
        ["F", "Player A (100)", "Player A", "100", "CPT", "9000", "Final", "SAS", "10"],
        ["F", "Player A (200)", "Player A", "200", "UTIL", "6000", "Final", "SAS", "10"],
    ]
    standings_rows = [
        ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup", "", "Player", "Pos", "%Drafted", "FPTS"],
        ["1", "1", "Alice", "0", "100", "CPT Player A", "", "Player A", "CPT", "2.00%", "38.62"],
    ]
    standings = parse_contest_standings(NBAShowdownSport, salary, standings_rows, positions_paid=1, vips=["Alice"])
    lineupobj = standings.vip_list[0].lineupobj
    assert lineupobj is not None
    (slot,) = lineupobj.lineup
    published = _fetch_single_lineup(
        _scorecard_entry(display_name="Player A", roster_position="CPT", score="38.62"), standings.slot_listings
    )

    assert slot.fpts == pytest.approx(25.75)
    assert published.players[0].pts == 38.62


def test_scorecard_facts_by_name_joins_each_slots_draftable_id_to_one_player_and_skips_locked_rows():
    def vip_player(name, draftable_id, stats):
        return VipPlayer("FLEX", name, "0", 5000, "", "", "", "", "", "", stats, draftable_id=draftable_id)

    lineup = VipLineup(
        "Alice",
        "1",
        "0",
        "0",
        "ek1",
        0,
        [vip_player("Player A", "201", "30 pts"), vip_player("LOCKED 🔒", None, "hidden")],
    )

    assert vip_mod.scorecard_facts_by_name([lineup]) == {"Player A": {"stats_text": "30 pts"}}


def test_scorecard_facts_by_name_keys_an_accented_name_as_the_salary_file_pool_does():
    player = VipPlayer("FLEX", "Luka Dončić", "0", 5000, "", "", "", "", "", "", "30 pts", draftable_id="201")
    lineup = VipLineup("Alice", "1", "0", "0", "ek1", 0, [player])

    assert vip_mod.scorecard_facts_by_name([lineup]) == {"Luka Doncic": {"stats_text": "30 pts"}}


def test_scorecard_facts_by_name_omits_a_name_two_players_of_one_lineup_share():
    def vip_player(position, draftable_id, stats):
        return VipPlayer(position, "Josh Allen", "0", 5000, "", "", "", "", "", "", stats, draftable_id=draftable_id)

    same_name_twice = VipLineup(
        "Alice", "1", "0", "0", "ek1", 0, [vip_player("QB", "5", "QB"), vip_player("FLEX", "9", "LB")]
    )
    other_lineup = VipLineup("Bob", "2", "0", "0", "ek2", 0, [vip_player("FLEX", "9", "LB")])

    assert vip_mod.scorecard_facts_by_name([same_name_twice, other_lineup]) == {}
