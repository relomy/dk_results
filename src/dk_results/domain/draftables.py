"""DraftKings draftables payload for one draft group.

``Draftables`` is a read-only DTO validated once at the DraftKings-payload
boundary (see ADR-0003). Construct it only via :meth:`Draftables.from_payload`,
which raises a naming :class:`pydantic.ValidationError` on drift. It parses only
what a player's Matchup and the games need and ignores every other field. Its output,
:meth:`Draftables.matchups_by_draftable_id`, is a plain ``dict`` so pydantic
types stay inside this adapter.
"""

import datetime
import functools
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidatorFunctionWrapHandler, field_validator

from dk_results.domain.game_clock import minutes_remaining

logger = logging.getLogger(__name__)

_CONFIG = ConfigDict(frozen=True, populate_by_name=True, extra="ignore")


GameState = Literal["upcoming", "live", "final", "unknown"]

# ``CompetitionOver`` is finished but not yet official.
_GAME_STATES: dict[str, GameState] = {
    "Upcoming": "upcoming",
    "Live": "live",
    "CompetitionOver": "final",
    "ScoresOfficial": "final",
}


@functools.cache
def _warn_unrecognised_state(state: str) -> None:
    """Log each unrecognised ``competitionState`` once per process, which is one job run."""
    logger.warning("unrecognised competitionState=%r; publishing the game as unknown", state)


def _game_state(raw: str | None) -> GameState:
    state = _GAME_STATES.get(raw or "")
    if state is None and raw:
        _warn_unrecognised_state(raw)
    return state or "unknown"


@dataclass(frozen=True)
class Game:
    """One Competition as a game: who plays, its state and its scheduled start (UTC, whole seconds)."""

    competition_id: int
    away: str
    home: str
    state: GameState
    start_time: datetime.datetime
    time_remaining_minutes: float | None = None


def _utc(value: str | None) -> datetime.datetime | None:
    """``value`` as a UTC time to the second, or ``None`` when absent, zone-less or unparseable."""
    if not value:
        return None
    try:
        parsed = datetime.datetime.fromisoformat(value.strip())
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.astimezone(datetime.UTC).replace(microsecond=0)


def _none_when_invalid(value: Any, handler: ValidatorFunctionWrapHandler) -> Any:
    """Validate ``value`` as the field's type, or give ``None`` when it has the wrong type."""
    try:
        return handler(value)
    except ValidationError:
        return None


class _Team(BaseModel):
    model_config = _CONFIG

    abbreviation: str | None = None

    _lenient = field_validator("abbreviation", mode="wrap")(_none_when_invalid)


class _Attribute(BaseModel):
    model_config = _CONFIG

    type_id: int = Field(alias="typeId")
    value: str


class _Competition(BaseModel):
    """One Competition (real-world game or event) in the draft group."""

    model_config = _CONFIG

    # Every field is optional here, so one incomplete Competition is skipped (no game, no
    # matchup) instead of failing the whole payload.
    competition_id: int | None = Field(default=None, alias="competitionId")
    home_team: _Team | None = Field(default=None, alias="homeTeam")
    away_team: _Team | None = Field(default=None, alias="awayTeam")
    competition_state: str | None = Field(default=None, alias="competitionState")
    start_time: str | None = Field(default=None, alias="startTime")
    sport: str | None = None
    attributes: list[_Attribute] | None = Field(default=None, alias="competitionAttributes")

    # A wrong-typed field is as incomplete as a missing one: the Competition is skipped, not the payload.
    _lenient = field_validator(
        "competition_id",
        "home_team",
        "away_team",
        "competition_state",
        "start_time",
        "sport",
        "attributes",
        mode="wrap",
    )(_none_when_invalid)

    def _teams(self) -> tuple[str, str] | None:
        """The (home, away) abbreviations, or ``None`` when one is missing, empty, or both are the same."""
        home = getattr(self.home_team, "abbreviation", None)
        away = getattr(self.away_team, "abbreviation", None)
        if not home or not away or home == away:
            return None
        return home, away

    def has_unusable_start_time(self) -> bool:
        """Whether a ``startTime`` was given but is unparseable or has no zone."""
        return bool(self.start_time) and _utc(self.start_time) is None

    def game(self) -> Game | None:
        """This Competition as a snapshot game, or ``None`` when it lacks an ID, a team or a start time."""
        teams = self._teams()
        start_time = _utc(self.start_time)
        if self.competition_id is None or teams is None or start_time is None:
            return None
        home, away = teams
        state = _game_state(self.competition_state)
        return Game(
            competition_id=self.competition_id,
            away=away,
            home=home,
            state=state,
            start_time=start_time,
            time_remaining_minutes=self._time_remaining(state),
        )

    def _time_remaining(self, state: GameState) -> float | None:
        """Minutes left while live, when the Competition's clock can be trusted."""
        if state != "live":
            return None
        return minutes_remaining(self.sport, {a.type_id: a.value for a in self.attributes or []})

    def matchup_for(self, team: str) -> str | None:
        """The Matchup for a player on ``team``, or ``None`` when there is no opponent."""
        teams = self._teams()
        if teams is None:
            return None
        home, away = teams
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
        competitions = {c.competition_id: c for c in self.competitions if c.competition_id is not None}
        matchups: dict[str, str | None] = {}
        for draftable in self.draftables:
            competition = competitions.get(draftable.competition.competition_id)
            matchup = competition.matchup_for(draftable.team_abbreviation) if competition else None
            matchups[str(draftable.draftable_id)] = matchup
        return matchups

    def games(self) -> list[Game]:
        """Each Competition with an opponent and a start time as a game, once per ID, by start time then ID."""
        unusable = sum(competition.has_unusable_start_time() for competition in self.competitions)
        if unusable:
            logger.warning("skipped %d competitions with an unparseable or zone-less startTime", unusable)
        games: dict[int, Game] = {}
        for competition in self.competitions:
            game = competition.game()
            if game is not None:
                games.setdefault(game.competition_id, game)
        return sorted(games.values(), key=lambda game: (game.start_time, game.competition_id))
