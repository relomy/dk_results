import dataclasses
import logging

import pytest

from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.sport import NBAShowdownSport, NFLShowdownSport, NFLSport

from .helpers import (
    _nba_showdown_salary,
    _nba_showdown_standings,
    _salary_rows,
    _showdown_salary,
    _showdown_salary_with_dst,
    _showdown_standings,
    _showdown_standings_with_trailing_space,
    _standings_rows,
    _standings_rows_for_draftable_id,
    _user,
)


def test_showdown_non_cashing_and_vip():
    standings = parse_contest_standings(
        NFLShowdownSport,
        _showdown_salary(),
        _showdown_standings(),
        positions_paid=1,
        vips=["VIP"],
    )
    assert standings.vip_list
    assert standings.non_cashing_users == 1
    assert standings.non_cashing_avg_pmr > 0
    assert "Captain" in standings.non_cashing_players


def test_showdown_resolves_dst_in_last_flex_slot_with_trailing_space():
    standings = parse_contest_standings(
        NFLShowdownSport,
        _showdown_salary_with_dst(),
        _showdown_standings_with_trailing_space(),
        positions_paid=1,
    )

    user = standings.users[0]
    assert user.lineupobj
    assert [slot.pos for slot in user.lineupobj.lineup] == ["CPT", "FLEX"]
    assert [slot.name for slot in user.lineupobj.lineup] == ["Josh Allen", "Lions"]


def test_showdown_resolves_dst_in_captain_slot():
    standings_rows = [
        ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"],
        ["1", "1", "dlmurray24", "0", "158.1", "CPT Lions FLEX Josh Allen "],
    ]

    standings = parse_contest_standings(
        NFLShowdownSport,
        _showdown_salary_with_dst(),
        standings_rows,
        positions_paid=1,
    )

    user = standings.users[0]
    assert user.lineupobj
    assert [slot.pos for slot in user.lineupobj.lineup] == ["CPT", "FLEX"]
    assert [slot.name for slot in user.lineupobj.lineup] == ["Lions", "Josh Allen"]


def test_showdown_resolves_multi_word_name_in_trailing_space_last_slot():
    # The trailing-space bug isn't specific to short, single-word DST names —
    # confirm a multi-word player name in the last slot survives the same way.
    salary_rows = [
        *_showdown_salary_with_dst(),
        ["WR", "Amon-Ra St. Brown (5)", "Amon-Ra St. Brown", "5", "CPT", "15600", "Final", "DET", "28.7"],
        ["WR", "Amon-Ra St. Brown (6)", "Amon-Ra St. Brown", "6", "FLEX", "10400", "Final", "DET", "28.7"],
    ]
    standings_rows = [
        ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"],
        ["1", "1", "dlmurray24", "0", "158.1", "CPT Josh Allen FLEX Amon-Ra St. Brown "],
    ]

    standings = parse_contest_standings(
        NFLShowdownSport,
        salary_rows,
        standings_rows,
        positions_paid=1,
    )

    user = standings.users[0]
    assert user.lineupobj
    assert [slot.pos for slot in user.lineupobj.lineup] == ["CPT", "FLEX"]
    assert [slot.name for slot in user.lineupobj.lineup] == ["Josh Allen", "Amon-Ra St. Brown"]


def test_classic_nfl_resolves_trailing_space_on_last_dst_slot():
    # The trailing-space bug applies to any sport's last roster slot, not
    # just Showdown's FLEX/CPT — classic NFL's last slot is DST.
    salary_rows = [
        *_salary_rows(),
        ["DST", "", "Bears", "", "DST", "3000", "CHI@GB", "CHI", ""],
    ]
    standings_rows = [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        [
            "1",
            "111",
            "CashUser",
            "0",
            "150",
            (
                "QB Tom Brady RB Derrick Henry RB Derrick Henry WR Justin Jefferson "
                "WR Justin Jefferson WR Justin Jefferson TE Travis Kelce FLEX Travis Kelce DST Bears "
            ),
        ],
    ]

    standings = parse_contest_standings(NFLSport, salary_rows, standings_rows, positions_paid=1)

    user = standings.users[0]
    assert user.lineupobj
    assert user.lineupobj.lineup[-1].pos == "DST"
    assert user.lineupobj.lineup[-1].name == "Bears"


def test_contest_standings_is_frozen():
    standings = parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    field_name = "min_rank"
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(standings, field_name, 99)


def test_vip_log_uses_vip_user_format(caplog):
    with caplog.at_level(logging.DEBUG):
        parse_contest_standings(
            NFLSport,
            _salary_rows(),
            _standings_rows(),
            positions_paid=1,
            vips=["CashUser"],
        )
    messages = [r.message for r in caplog.records]
    assert any("vip_user" in m and "name=CashUser" in m and "salary_rem=" in m for m in messages)
    assert not any(m.startswith("found VIP") for m in messages)
    assert not any("VIP: [User]" in m for m in messages)


def test_non_cashing_log_uses_key_value_format(caplog):
    with caplog.at_level(logging.DEBUG):
        parse_contest_standings(NFLSport, _salary_rows(), _standings_rows(), positions_paid=1)
    messages = [r.message for r in caplog.records]
    assert any(m.startswith("non_cashing") and "users=" in m and "total_pmr=" in m for m in messages)
    assert not any("non_cashing:" in m for m in messages)


def test_parse_keeps_draftable_id_from_salary_csv_id_column():
    salary_rows = [
        ["Position", "Name + ID", "Name", "ID", "Roster Position", "Salary", "Game Info", "TeamAbbrev"],
        ["RB", "Jadan Baugh (44324584)", "Jadan Baugh", "44324584", "RB/FLEX", "6000", "FLA@UGA", "FLA"],
    ]

    standings = parse_contest_standings(NFLSport, salary_rows, _standings_rows_for_draftable_id(), positions_paid=1)

    assert standings.players["Jadan Baugh"].draftable_id == "44324584"


def test_parse_without_id_column_leaves_draftable_id_unset():
    salary_rows = [
        ["Position", "Name", "Roster Position", "Salary", "Game Info", "TeamAbbrev"],
        ["RB", "Jadan Baugh", "RB/FLEX", "6000", "FLA@UGA", "FLA"],
    ]

    standings = parse_contest_standings(NFLSport, salary_rows, _standings_rows_for_draftable_id(), positions_paid=1)

    player = standings.players["Jadan Baugh"]
    assert player.draftable_id is None
    assert player.salary == 6000


def test_top_showdown_captains_are_one_info_line_and_not_printed(caplog, capsys):
    from dk_results.domain import contest_standings as contest_standings_module

    logger = logging.getLogger("test.captains")
    with caplog.at_level(logging.DEBUG):
        contest_standings_module._log_top_showdown_captains(NFLShowdownSport, [_user()] * 4, {"A": 3, "B": 1}, logger)

    assert capsys.readouterr().out == ""
    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [
        (logging.INFO, "top_captains A=75.00% [3/4]; B=25.00% [1/4]")
    ]


def test_top_showdown_captains_logs_nothing_for_other_sports(caplog):
    from dk_results.domain import contest_standings as contest_standings_module

    with caplog.at_level(logging.DEBUG):
        contest_standings_module._log_top_showdown_captains(
            NFLSport, [_user()], {"A": 1}, logging.getLogger("test.captains")
        )

    assert caplog.records == []


def test_nba_showdown_resolves_same_player_as_captain_and_as_util():
    standings = parse_contest_standings(
        NBAShowdownSport,
        _nba_showdown_salary(),
        _nba_showdown_standings(),
        positions_paid=1,
        vips=["VIP"],
    )

    assert [user.name for user in standings.vip_list] == ["VIP"]
    slots_by_user = {
        user.name: [(slot.pos, slot.name) for slot in user.lineupobj.lineup]
        for user in standings.users
        if user.lineupobj is not None
    }
    # Slots come back in roster order, then by name.
    assert slots_by_user == {
        "VIP": [
            ("CPT", "Victor Wembanyama"),
            ("UTIL", "Baylor Scheierman"),
            ("UTIL", "Carter Bryant"),
            ("UTIL", "Jayson Tatum"),
            ("UTIL", "Neemias Queta"),
            ("UTIL", "Paul George"),
        ],
        "other": [
            ("CPT", "Jayson Tatum"),
            ("UTIL", "Baylor Scheierman"),
            ("UTIL", "Carter Bryant"),
            ("UTIL", "Neemias Queta"),
            ("UTIL", "Paul George"),
            ("UTIL", "Victor Wembanyama"),
        ],
    }


def test_nba_showdown_each_slot_carries_its_own_salary_and_draftable_id():
    standings = parse_contest_standings(
        NBAShowdownSport,
        _nba_showdown_salary(),
        _nba_showdown_standings(),
        positions_paid=1,
        vips=["VIP", "other"],
    )

    by_vip = {
        vip.name: {(slot.pos, slot.name): (slot.salary, slot.draftable_id) for slot in vip.lineup}
        for vip in standings.vip_list
    }
    # Wembanyama: util 13000 (id 200), captain 19500 (id 100). Tatum: util 11200 (id 201), captain 16800 (id 101).
    assert by_vip["VIP"][("CPT", "Victor Wembanyama")] == (19500, "100")
    assert by_vip["VIP"][("UTIL", "Jayson Tatum")] == (11200, "201")
    assert by_vip["other"][("CPT", "Jayson Tatum")] == (16800, "101")
    assert by_vip["other"][("UTIL", "Victor Wembanyama")] == (13000, "200")
    # The pool keeps one row per person, priced UTIL/FLEX.
    assert standings.players["Victor Wembanyama"].salary == 13000
    assert standings.players["Victor Wembanyama"].draftable_id == "200"


def test_nba_showdown_remaining_salary_deducts_the_captain_price():
    standings = parse_contest_standings(NBAShowdownSport, _nba_showdown_salary(), _nba_showdown_standings())

    # Captain Wembanyama 19500 + UTIL 11200 + 9400 + 7600 + 5800 + 4000 = 57500.
    # Captain Tatum 16800 + UTIL 13000 + 9400 + 7600 + 5800 + 4000 = 56600.
    assert {user.name: user.salary for user in standings.users} == {"VIP": 50000 - 57500, "other": 50000 - 56600}


def test_nfl_showdown_vip_captain_carries_the_captain_listing():
    standings = parse_contest_standings(
        NFLShowdownSport,
        _showdown_salary_with_dst(),
        _showdown_standings_with_trailing_space(),
        positions_paid=1,
        vips=["dlmurray24"],
    )

    slots = {slot.pos: (slot.name, slot.salary, slot.draftable_id) for slot in standings.vip_list[0].lineup}
    assert slots == {"CPT": ("Josh Allen", 17100, "1"), "FLEX": ("Lions", 3400, "4")}
    assert standings.players["Josh Allen"].salary == 11400
