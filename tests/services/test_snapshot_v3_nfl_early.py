"""A snapshot that carries both NFLEarly and NFLAfternoon."""

import copy
import json

from dk_results.paths import repo_file
from dk_results.services.snapshot_v3.models.envelope import contract_violations
from dk_results.services.snapshot_v3.validate import validate_v3_envelope


def _sport_payload(golden_payload, sport):
    payload = copy.deepcopy(golden_payload)
    for contest in payload["contests"]:
        contest["sport"] = sport
        contest["contest_key"] = f"{sport}:{contest['contest_id']}"
    primary = payload["primary_contest"]
    primary["contest_key"] = f"{sport}:{primary['contest_id']}"
    return payload


def _upcoming(sport):
    return {
        "contest_id": "1",
        "contest_key": f"{sport}:1",
        "name": "Main",
        "draftkings_sport": "NFL",
        "start_time": "2027-01-03T18:00:00Z",
        "draftkings_url": "https://www.draftkings.com/contest/gamecenter/1#/",
        "vips": [],
        "vips_complete": False,
    }


def test_the_contract_and_validator_accept_nflearly_and_nflafternoon() -> None:
    envelope = json.loads(repo_file("contract", "goldens", "nfl_mid_slate.json").read_text(encoding="utf-8"))
    golden_payload = envelope["sports"]["nfl"]
    sports = ("nflearly", "nflafternoon")
    envelope["sports"] = {sport: _sport_payload(golden_payload, sport) for sport in sports}
    envelope["upcoming_contests"] = {sport: _upcoming(sport) for sport in sports}

    assert contract_violations(envelope) == []
    assert validate_v3_envelope(envelope) == []
