"""DraftKings draftables payload for one draft group.

``Draftables`` is a read-only DTO validated once at the DraftKings-payload
boundary (see ADR-0003). Construct it only via :meth:`Draftables.from_payload`,
which raises a naming :class:`pydantic.ValidationError` on drift. It parses only
what a player's Matchup needs and ignores every other field. Its output,
:meth:`Draftables.matchups_by_draftable_id`, is a plain ``dict`` so pydantic
types stay inside this adapter.
"""

import datetime
from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

_CONFIG = ConfigDict(frozen=True, populate_by_name=True, extra="ignore")


_GAME_STATES = {"Upcoming": "upcoming", "Live": "live", "ScoresOfficial": "final"}


def _utc_iso(value: str | None) -> str | None:
    """``value`` as ISO 8601 UTC to the second, or ``None`` when absent or unparseable."""
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(datetime.UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class _Team(BaseModel):
    model_config = _CONFIG

    abbreviation: str


class _Competition(BaseModel):
    """One Competition (real-world game or event) in the draft group."""

    model_config = _CONFIG

    competition_id: int = Field(alias="competitionId")
    home_team: _Team = Field(alias="homeTeam")
    away_team: _Team = Field(alias="awayTeam")
    competition_state: str = Field(alias="competitionState")
    start_time: str | None = Field(default=None, alias="startTime")

    def game(self) -> dict[str, Any] | None:
        """This Competition as a snapshot game, or ``None`` when it has no opponent or start time."""
        home = self.home_team.abbreviation
        away = self.away_team.abbreviation
        start_time = _utc_iso(self.start_time)
        if home == away or start_time is None:
            return None
        return {
            "competition_id": self.competition_id,
            "away": away,
            "home": home,
            "state": _GAME_STATES.get(self.competition_state, "unknown"),
            "start_time": start_time,
        }

    def matchup_for(self, team: str) -> str | None:
        """The Matchup for a player on ``team``, or ``None`` when there is no opponent."""
        home = self.home_team.abbreviation
        away = self.away_team.abbreviation
        if home == away:
            return None
        if team == home:
            return f"vs. {away}"
        if team == away:
            return f"at {home}"
        return None


class _CompetitionRef(BaseModel):
    model_config = _CONFIG

    competition_id: int = Field(alias="competitionId")


class _Draftable(BaseModel):
    """One player in one roster slot."""

    model_config = _CONFIG

    draftable_id: int = Field(alias="draftableId")
    team_abbreviation: str = Field(alias="teamAbbreviation")
    competition: _CompetitionRef


class Draftables(BaseModel):
    """A validated, frozen DraftKings draftables payload."""

    model_config = _CONFIG

    draftables: list[_Draftable]
    competitions: list[_Competition]

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> "Draftables":
        """Validate a raw draftables payload. This is the only supported construction path."""
        return cls.model_validate(payload)

    def matchups_by_draftable_id(self) -> dict[str, str | None]:
        """Map each draftable ID (as a string, like the salary CSV ``ID``) to its Matchup.

        A draftable maps to ``None`` when its Competition has no opponent for it.
        """
        competitions = {competition.competition_id: competition for competition in self.competitions}
        matchups: dict[str, str | None] = {}
        for draftable in self.draftables:
            competition = competitions.get(draftable.competition.competition_id)
            matchup = competition.matchup_for(draftable.team_abbreviation) if competition else None
            matchups[str(draftable.draftable_id)] = matchup
        return matchups

    def games(self) -> list[dict[str, Any]]:
        """Each Competition with an opponent and a start time as a game, ordered by start time then ID."""
        games = [game for competition in self.competitions if (game := competition.game()) is not None]
        return sorted(games, key=lambda game: (game["start_time"], game["competition_id"]))
