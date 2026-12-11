from dk_results.domain.user import User


def _salary_rows():
    return [
        ["Position", "ID", "Name", "ID2", "Roster Position", "Salary", "Game Info", "TeamAbbrev", "AvgPoints"],
        ["QB", "", "Tom Brady", "", "QB", "7000", "NE@NYJ", "NE", ""],
        ["RB", "", "Derrick Henry", "", "RB/FLEX", "8000", "TEN@IND", "TEN", ""],
        ["WR", "", "Justin Jefferson", "", "WR/FLEX", "9000", "MIN@GB", "MIN", ""],
        ["TE", "", "Travis Kelce", "", "TE", "7500", "KC@LAC", "KC", ""],
    ]


def _standings_rows():
    return [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "CashUser", "0", "150", "QB Tom Brady RB Derrick Henry WR Justin Jefferson TE Travis Kelce"],
        ["2", "222", "NonCashUser", "15", "120", "QB Tom Brady RB Derrick Henry WR Justin Jefferson TE Travis Kelce"],
    ]


def _tied_standings_rows():
    """Paid positions = 4; ties inside the line, a tie at the line, rows out of score order."""
    cash = "QB Tom Brady"
    non_cash = "RB Derrick Henry"
    return [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["2", "1", "TiedInside1", "0", "90", cash],
        ["1", "2", "Leader", "0", "100", cash],
        ["4", "3", "AtLine1", "0", "80", cash],
        ["2", "4", "TiedInside2", "0", "90", cash],
        ["4", "5", "AtLine2", "0", "80", cash],
        ["6", "6", "Below1", "10", "70", non_cash],
        ["7", "7", "Below2", "20", "60", non_cash],
    ]


def _showdown_salary():
    return [
        ["Position", "", "Name", "", "Roster Pos", "Salary", "Game Info", "Team", "APPG"],
        ["CPT", "", "Captain", "", "CPT", "5000", "AAA@BBB 7:00PM", "AAA", "0"],
        ["FLEX", "", "Final Guy", "", "FLEX", "4000", "Final", "BBB", "0"],
    ]


def _showdown_standings():
    return [
        ["Rank", "EntryId", "User", "PMR", "Points", "Lineup"],
        ["2", "1", "VIP", "10", "5", "CPT Captain FLEX Final Guy", "", "Missing", "CPT", "50%", "10"],
    ]


def _showdown_salary_with_dst():
    # Trimmed from a real DKSalaries_NFLShowdown export: a skill player plus a
    # DST, each present twice (once priced for CPT, once for FLEX), which is
    # how DraftKings lists every showdown-eligible player.
    return [
        [
            "Position",
            "Name + ID",
            "Name",
            "ID",
            "Roster Position",
            "Salary",
            "Game Info",
            "TeamAbbrev",
            "AvgPointsPerGame",
        ],
        ["QB", "Josh Allen (1)", "Josh Allen", "1", "CPT", "17100", "Final", "BUF", "38.7"],
        ["QB", "Josh Allen (2)", "Josh Allen", "2", "FLEX", "11400", "Final", "BUF", "38.7"],
        ["DST", "Lions (3)", "Lions", "3", "CPT", "5100", "Final", "DET", "10"],
        ["DST", "Lions (4)", "Lions", "4", "FLEX", "3400", "Final", "DET", "10"],
    ]


NBA_SHOWDOWN_PLAYERS = (
    "Victor Wembanyama",
    "Jayson Tatum",
    "Paul George",
    "Neemias Queta",
    "Baylor Scheierman",
    "Carter Bryant",
)


def _nba_showdown_salary():
    # DKSalaries_NBAShowdown layout: every player listed twice, once priced
    # for CPT and once for UTIL, each with its own ID.
    header = [
        "Position",
        "Name + ID",
        "Name",
        "ID",
        "Roster Position",
        "Salary",
        "Game Info",
        "TeamAbbrev",
        "AvgPointsPerGame",
    ]
    rows = [header]
    for index, name in enumerate(NBA_SHOWDOWN_PLAYERS):
        util_salary = 13000 - index * 1800
        for slot, draftable_id, salary in (
            ("CPT", 100 + index, util_salary * 3 // 2),
            ("UTIL", 200 + index, util_salary),
        ):
            rows.append(
                ["F", f"{name} ({draftable_id})", name, str(draftable_id), slot, str(salary), "SAS@BOS", "SAS", "30"]
            )
    return rows


def _nba_showdown_standings():
    # Two lineups sharing all six players: Wembanyama is Captain in the
    # first and UTIL in the second, Tatum the reverse.
    first = (
        "CPT Victor Wembanyama UTIL Jayson Tatum UTIL Paul George "
        "UTIL Neemias Queta UTIL Baylor Scheierman UTIL Carter Bryant "
    )
    second = (
        "CPT Jayson Tatum UTIL Victor Wembanyama UTIL Paul George "
        "UTIL Neemias Queta UTIL Baylor Scheierman UTIL Carter Bryant "
    )
    return [
        ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"],
        ["1", "1", "VIP", "0", "200", first],
        ["2", "2", "other", "0", "100", second],
    ]


def _showdown_standings_with_trailing_space():
    # Trimmed from the real contest-standings-195677858.csv: DraftKings ends
    # the Lineup field with a trailing space after its last slot.
    return [
        ["Rank", "EntryId", "EntryName", "TimeRemaining", "Points", "Lineup"],
        ["1", "1", "dlmurray24", "0", "158.1", "CPT Josh Allen FLEX Lions "],
    ]


def _standings_rows_for_draftable_id():
    return [
        ["rank", "player_id", "name", "pmr", "pts", "lineup_str"],
        ["1", "111", "CashUser", "0", "150", "QB Jadan Baugh"],
    ]


def _user() -> User:
    return User(rank=1, player_id="1", name="UserA", pmr="0", pts=1.0, lineup_str="")
