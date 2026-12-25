from dk_results.cli.find_new_double_ups import process_sport
from dk_results.domain.contest import Contest
from dk_results.domain.sport import NFLSport
from dk_results.persistence.contestdatabase import ContestDatabase


def _contest_payload(dk_id: int):
    return {
        "sd": "1700000000000",
        "n": "Contest",
        "id": dk_id,
        "dg": 111,
        "po": 0,
        "m": 200,
        "a": 10,
        "ec": 0,
        "mec": 1,
        "attr": {"IsDoubleUp": True, "IsGuaranteed": True},
        "gameType": "Classic",
        "gameTypeId": 1,
    }


def test_process_sport_adds_double_up_when_another_contest_has_null_flags():
    qualifying = _contest_payload(1)
    null_flags = {**_contest_payload(2), "attr": {"IsDoubleUp": None, "IsGuaranteed": None, "IsStarred": None}}
    inserted: list[int] = []

    class FakeDB(ContestDatabase):
        def __init__(self) -> None:
            super().__init__(":memory:")

        def ensure_schema(self) -> None:
            return None

        def compare_contests(self, contests: list[Contest]) -> list[int]:
            return [c.id for c in contests]

        def insert_contests(self, contests: list[Contest]) -> None:
            inserted.extend(c.id for c in contests)

    def fake_fetch_lobby(_sport, _url, **_kwargs):
        return [null_flags, qualifying], [111], {"DraftGroups": []}

    process_sport("NFL", {"NFL": NFLSport}, FakeDB(), None, fetch_lobby=fake_fetch_lobby)

    assert inserted == [1]
