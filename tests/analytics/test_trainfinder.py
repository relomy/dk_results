import csv
from pathlib import Path

import pytest

from dk_results.analytics.trainfinder import TrainCluster, TrainFinder
from dk_results.domain.contest_standings import parse_contest_standings
from dk_results.domain.lineup import Lineup, LineupSlot, LockedSlot, SlotPlayer
from dk_results.domain.player import Player
from dk_results.domain.sport import NBASport, NFLSport, Sport
from dk_results.domain.user import User
from dk_results.services.snapshot_v3 import sections

RECORDED_RUN = Path(__file__).parent.parent / "feed" / "recorded_run"


def _slot(slot: str) -> LineupSlot:
    """``"FLEX:Ann"`` is Ann held in FLEX; ``"FLEX"`` is a hidden FLEX slot."""
    pos, _, name = slot.partition(":")
    if not name:
        return LockedSlot(pos)
    return SlotPlayer(Player(name, pos, pos, 10000, "", ""), pos, 10000, None)


def _user(entry_key: str, *slots: str) -> User:
    user = User(1, entry_key, entry_key, "20", 100.0, "")
    lineup = Lineup.__new__(Lineup)
    lineup.lineup = [_slot(slot) for slot in slots]
    user.set_lineup_obj(lineup)
    return user


def _trains(*users: User) -> list[tuple[str, ...]]:
    clusters = TrainFinder(list(users)).get_users_above_salary_spent(40000)
    return sorted(cluster.entry_keys for cluster in clusters.values())


def test_train_analysis_returns_typed_clusters() -> None:
    users = [User(1, "e1", "one", "20", 100.0, ""), User(2, "e2", "two", "20", 100.0, "")]
    (cluster,) = TrainFinder(users).get_users_above_salary_spent(50000).values()
    assert isinstance(cluster, TrainCluster)
    assert cluster.user_count == 2


def test_the_order_of_players_across_slots_does_not_matter() -> None:
    assert _trains(_user("e1", "RB:Ann", "FLEX:Bo"), _user("e2", "RB:Bo", "FLEX:Ann")) == [("e1", "e2")]


def test_a_different_captain_makes_a_different_lineup() -> None:
    trains = _trains(
        _user("e1", "CPT:Ann", "FLEX:Bo"),
        _user("e2", "CPT:Bo", "FLEX:Ann"),
        _user("e3", "CPT:Ann", "FLEX:Bo"),
    )

    assert trains == [("e1", "e3"), ("e2",)]


def test_hidden_players_may_differ_and_sit_in_different_slots() -> None:
    trains = _trains(_user("e1", "RB:Ann", "RB:Bo", "FLEX"), _user("e2", "RB", "RB:Bo", "FLEX:Ann"))

    assert trains == [("e1", "e2")]


def test_entries_sharing_only_points_and_pmr_split_into_single_entries() -> None:
    assert _trains(_user("e1", "RB:Ann", "RB:Bo"), _user("e2", "RB:Cy", "RB:Di")) == [("e1",), ("e2",)]


def _visible_players(user: User) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Read apart from ``TrainFinder``'s own key, so the test below does not just repeat it."""
    assert user.lineupobj is not None
    shown = [slot for slot in user.lineupobj.lineup if slot.name != "LOCKED 🔒"]
    captains = sorted(slot.name for slot in shown if slot.pos == "CPT")
    others = sorted(slot.name for slot in shown if slot.pos != "CPT")
    return tuple(captains), tuple(others)


@pytest.mark.parametrize(
    ("sport", "salary_file", "standings_file"),
    [
        (NFLSport, "salary_0015.csv", "standings_0011.csv"),
        (NFLSport, "salary_0016.csv", "standings_0012.csv"),
        (NBASport, "salary_0014.csv", "standings_0013.csv"),
    ],
)
def test_no_published_train_in_a_recorded_contest_mixes_visible_lineups(
    sport: type[Sport], salary_file: str, standings_file: str
) -> None:
    def rows(name: str) -> list[list[str]]:
        with (RECORDED_RUN / name).open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.reader(handle))

    results = parse_contest_standings(sport, rows(salary_file), rows(standings_file))
    users = {user.player_id: user for user in results.users}

    trains = sections.build_train_clusters(results)

    assert trains
    for train in trains:
        visible = {_visible_players(users[entry_key]) for entry_key in train["entry_keys"]}
        assert len(visible) == 1, train["lineup_signature"]
