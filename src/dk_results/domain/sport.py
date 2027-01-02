import re
from collections.abc import Iterator, Mapping
from datetime import date, time, timedelta
from decimal import Decimal
from types import MappingProxyType
from typing import NamedTuple

from .points import CAPTAIN_MULTIPLIER
from .slot_listings import CAPTAIN_SLOT


class StartWindow(NamedTuple):
    """Half-open ``[start, end)`` time-of-day range in ET; ``end=None`` runs to end of day."""

    start: time
    end: time | None = None

    def contains(self, value: time) -> bool:
        return value >= self.start and (self.end is None or value < self.end)


class Sport:
    """Base class-level configuration for a DraftKings DFS sport variant.

    ``name`` is the canonical application-level variant identity (for example,
    ``NFLShowdown``); ``draftkings_sport`` is its DraftKings sport, the sport
    the lobby and API file it under (for example, ``NFL``). When the latter is
    omitted, the variant name is used.
    """

    draftkings_sport: str = ""
    name: str = ""
    positions: tuple[str, ...] = ()

    salary_cap: int = 50000

    sheet_min_entry_fee: int = 25
    keyword: str = "%"

    # The Sheet tab this sport writes to; ``None`` means it has no tab.
    sheet_name: str | None = None
    lineup_range: str | None = None

    dub_min_entry_fee: int = 5
    dub_min_entries: int = 125
    # When a draft group has no double up of ``dub_min_entries``, take its largest
    # one with at least this many entries; ``None`` means take none.
    dub_fallback_min_entries: int | None = None

    # Suffix constraint for this sport's draft groups:
    #   None                -> unconstrained: any suffix, or none, passes
    #   ()                  -> must be suffixless
    #   (p1, p2, ...)       -> suffix must match one of these patterns; suffixless rejected
    #   (None, p1, p2, ...) -> suffixless OR one of these patterns
    suffixes: tuple[str | None, ...] | None = None
    _compiled_suffix_patterns: tuple[re.Pattern[str], ...] | None = None
    _suffix_patterns_cache_key: tuple[str | None, ...] | None = None

    contest_restraint_day: date | None = None
    # Start-time constraint: None -> any start time passes; otherwise the start
    # must fall inside at least one window.
    start_windows: tuple[StartWindow, ...] | None = None
    # ``False`` also accepts draft groups that DraftKings does not tag ``Featured``.
    requires_featured_tag: bool = True
    # Single-game sports only: two draft groups starting closer together than this
    # overlap (ADR-0023). When set, the ``Featured`` tag only decides between
    # overlapping night games; ``None`` ignores overlap, and ``requires_featured_tag``
    # then decides whether the tag is needed.
    min_start_gap: timedelta | None = None
    contest_restraint_type_id: int | None = None
    contest_restraint_game_type_id: int | None = None

    # Opt-in: a sport is optimized only once its ``positions`` layout is
    # confirmed against a real DraftKings salary file (see ADR-0005). An
    # unconfirmed sport stays off rather than risk shipping a wrong lineup.
    allow_optimizer: bool = False

    @classmethod
    def slot_multiplier(cls, slot: str) -> Decimal:
        """Scoring multiplier of a roster slot: 1.5 for the Showdown Captain, 1 otherwise."""
        return CAPTAIN_MULTIPLIER if slot == CAPTAIN_SLOT else Decimal(1)

    @classmethod
    def get_draftkings_sport(cls) -> str:
        if cls.draftkings_sport:
            return cls.draftkings_sport
        return cls.name

    @classmethod
    def get_primary_sport(cls) -> str:
        return cls.get_draftkings_sport()

    @classmethod
    def get_suffix_patterns(cls) -> tuple[re.Pattern[str], ...]:
        """Return compiled regex patterns for suffix filtering, excluding the suffixless sentinel."""
        current_key = cls.suffixes
        if cls._compiled_suffix_patterns is None or cls._suffix_patterns_cache_key != current_key:
            patterns = filter(None, current_key or ())
            cls._compiled_suffix_patterns = tuple(re.compile(pattern) for pattern in patterns)
            cls._suffix_patterns_cache_key = current_key
        return cls._compiled_suffix_patterns


def _build_sport_registry(sport_classes: Iterator[type[Sport]]) -> Mapping[str, type[Sport]]:
    registry: dict[str, type[Sport]] = {}
    for sport_cls in sport_classes:
        name = getattr(sport_cls, "name", None)
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Sport class {sport_cls.__name__} must define a non-empty string name")
        normalized_name = name.casefold()
        if any(existing.casefold() == normalized_name for existing in registry):
            raise ValueError(f"Duplicate sport name: {name}")
        registry[name] = sport_cls
    return MappingProxyType(dict(sorted(registry.items())))


def _sport_registry() -> Mapping[str, type[Sport]]:
    return SPORT_REGISTRY


def iter_sports() -> tuple[type[Sport], ...]:
    """Return built-in sport variants in canonical-name order."""
    return tuple(_sport_registry().values())


def get_sport_choices() -> Mapping[str, type[Sport]]:
    """Return the read-only canonical sport-variant registry."""
    return _sport_registry()


def get_sport(name: str) -> type[Sport] | None:
    """Return a sport class for a normalized name, or ``None`` if unknown."""
    if not isinstance(name, str):
        return None
    normalized = name.strip().casefold()
    return next((sport_cls for key, sport_cls in _sport_registry().items() if key.casefold() == normalized), None)


def require_sport(name: str) -> type[Sport]:
    """Return a sport class or raise a clear error for an unknown name."""
    sport_cls = get_sport(name)
    if sport_cls is None:
        raise ValueError(f"Unknown sport: {name}")
    return sport_cls


def get_sheet_name(sport_name: str) -> str | None:
    """Return the Sheet tab for a sport name, or ``None`` if it has no tab or is unknown."""
    sport_cls = get_sport(sport_name)
    return sport_cls.sheet_name if sport_cls else None


def get_lineup_range(sport_name: str) -> str | None:
    """Return the lineup range for a sport name, if configured."""
    sport_cls = get_sport(sport_name)
    return sport_cls.lineup_range if sport_cls else None


class NFLSport(Sport):
    """NFL sport configuration."""

    name = "NFL"
    sheet_name = "NFL"
    lineup_range = "J3:W999"

    # Classic only — excludes NFLShowdown (96) and other special game types
    # from the classic NFL draft-group pool. Without this, a Showdown draft
    # group could be selected as the live "NFL" contest and parsed with
    # classic QB/RB/WR/TE/FLEX/DST slots against Showdown's CPT/FLEX
    # layout, producing spurious "Unresolved lineup slot FLEX: <DST>"
    # errors for entrants who (legitimately, in Showdown) put a team
    # defense in FLEX.
    contest_restraint_game_type_id = 1

    # Suffixless, or a label that is exactly one weekday, e.g. "(Fri)" for
    # Christmas Day (ADR-0012). Excludes day ranges and labels with extra
    # words, and the Afternoon/Early/Turbo labels. (Afternoon Only) and
    # (Early Only) have sibling sports (NFLAfternoonSport, NFLEarlySport); the
    # others are not tracked.
    suffixes = (None, r"^\((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\)$")

    # optimizer
    positions = ("QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST")
    allow_optimizer = True


class NFLAfternoonSport(Sport):
    """NFL afternoon sport configuration."""

    name = "NFLAfternoon"
    sheet_name = "NFLAfternoon"
    lineup_range = "J3:W999"

    suffixes = (r"\(Afternoon Only\)",)

    # Classic only — (Afternoon Only) also appears on Tiers (51) and Snake
    # (189) draft groups; without this restraint those would be misrouted
    # into the Afternoon sheet with the wrong lineup shape.
    contest_restraint_game_type_id = 1

    dub_min_entry_fee = 25
    dub_min_entries = 125

    draftkings_sport = "NFL"

    # optimizer
    positions = ("QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST")


class NFLEarlySport(Sport):
    """NFL Early Only sport configuration."""

    name = "NFLEarly"

    suffixes = (r"^\(Early Only\)$",)
    # DraftKings leaves the Early Only slate untagged (ADR-0012).
    requires_featured_tag = False
    contest_restraint_game_type_id = 1

    dub_min_entry_fee = 25
    dub_min_entries = 125

    draftkings_sport = "NFL"

    # optimizer
    positions = ("QB", "RB", "RB", "WR", "WR", "WR", "TE", "FLEX", "DST")


class NFLShowdownSport(Sport):
    """NFL showdown sport configuration."""

    name = "NFLShowdown"
    sheet_name = "NFLShowdown"
    lineup_range = "J3:W999"

    dub_min_entry_fee = 25
    dub_min_entries = 125

    draftkings_sport = "NFL"

    # optimizer — layout confirmed from a real standings file: 1 CPT + 5 FLEX.
    # The slate prices each slot from its own salary listing and scores the CPT
    # at 1.5x base points. See ADR-0005.
    positions = ("CPT", "FLEX", "FLEX", "FLEX", "FLEX", "FLEX")
    allow_optimizer = True

    # DK sometimes uses team-vs-team suffixes and sometimes event labels
    # like "(Super Bowl LX)" for the same showdown game type; suffixless is
    # also allowed.
    suffixes = (None, r"\(\w{2,3} @ \w{2,3}\)", r"\([A-Za-z0-9 .'-]+\)")

    # Track every game that overlaps no other, Featured or not. 3h15 stands in
    # for a game's length. See ADR-0023.
    min_start_gap = timedelta(hours=3, minutes=15)
    dub_fallback_min_entries = 50
    contest_restraint_game_type_id = 96


class NBASport(Sport):
    """NBA sport configuration."""

    name = "NBA"
    sheet_name = "NBA"

    lineup_range = "J3:W999"
    dub_min_entry_fee = 2
    dub_min_entries = 100

    # Classic only (70) — excludes Showdown (81), Tiers (73), Points (343) and
    # other special game types, which would otherwise be parsed with the
    # classic layout. Suffix rules are unconstrained, so "(Night)" still passes.
    contest_restraint_game_type_id = 70

    # optimizer
    positions = ("PG", "SG", "SF", "PF", "C", "G", "F", "UTIL")
    allow_optimizer = True


class NBAShowdownSport(Sport):
    """NBA showdown sport configuration (added by hand, one-off contests)."""

    name = "NBAShowdown"

    draftkings_sport = "NBA"
    contest_restraint_game_type_id = 81

    # CPT + 5 UTIL, from a real DraftKings lineup builder. Optimizer stays off
    # (inherits the opt-in default): the CPT multiplier is not modelled. See ADR-0005.
    positions = ("CPT", "UTIL", "UTIL", "UTIL", "UTIL", "UTIL")


class CFBSport(Sport):
    """CFB sport configuration."""

    name = "CFB"
    sheet_name = "CFB"
    lineup_range = "J3:W999"

    sheet_min_entry_fee = 5
    dub_min_entry_fee = 2
    dub_min_entries = 100

    # optimizer — layout confirmed from a real standings file (QB, RB, RB, WR,
    # WR, WR, FLEX, S-FLEX); DraftKings encodes FLEX / S-FLEX eligibility in
    # each player's roster_pos.
    positions = ("QB", "RB", "RB", "WR", "WR", "WR", "FLEX", "S-FLEX")
    allow_optimizer = True


class GolfSport(Sport):
    """GOLF/PGA sport configuration."""

    name = "GOLF"
    sheet_name = "GOLF"
    lineup_range = "L8:Z56"

    sheet_min_entry_fee = 10
    dub_min_entry_fee = 2
    dub_min_entries = 100

    suffixes = (r"\(PGA TOUR\)",)
    contest_restraint_game_type_id = 6

    # optimizer — a DraftKings golf roster is six G slots.
    positions = ("G", "G", "G", "G", "G", "G")
    allow_optimizer = True


class PGAWeekendSport(Sport):
    """Weekend golf (rounds 3-4). The suffix and game type 33 are unconfirmed against live data (ADR-0022)."""

    name = "PGAWeekend"
    sheet_name = "PGAWeekend"
    draftkings_sport = "GOLF"
    lineup_range = "L3:T999"

    # optimizer — layout confirmed from a real standings file: six WG slots.
    positions = ("WG", "WG", "WG", "WG", "WG", "WG")
    allow_optimizer = True
    suffixes = (r"\(Weekend PGA TOUR\)",)
    contest_restraint_game_type_id = 33


class PGAShowdownSport(Sport):
    """One-round golf Showdown. The game type is the round (84-87), so none is constrained (ADR-0022)."""

    name = "PGAShowdown"
    sheet_name = "PGAShowdown"
    draftkings_sport = "GOLF"
    lineup_range = "L3:T999"

    # Roster unconfirmed, so the optimizer stays off.
    positions = ("G",)
    suffixes = (r"^\(Round [1-4]\)$",)


class MLBSport(Sport):
    """MLB sport configuration."""

    name = "MLB"
    sheet_name = "MLB"
    lineup_range = "J3:Z71"

    # optimizer — layout confirmed from a real standings file: 2 P, 1 each of
    # C/1B/2B/3B/SS, 3 OF = 10 slots.
    positions = ("P", "P", "C", "1B", "2B", "3B", "SS", "OF", "OF", "OF")
    allow_optimizer = True


class NascarSport(Sport):
    """NASCAR sport configuration."""

    name = "NAS"
    sheet_name = "NAS"
    lineup_range = "J3:W999"

    positions = ("D",)


class TennisSport(Sport):
    """Tennis sport configuration."""

    name = "TEN"
    sheet_name = "TEN"
    lineup_range = "J3:W999"

    positions = ("P",)


class NHLSport(Sport):
    name = "NHL"
    sheet_name = "NHL"
    lineup_range = "J3:W999"
    positions = ("C", "W", "D", "G", "UTIL")


class XFLSport(Sport):
    name = "XFL"
    sheet_name = "XFL"
    lineup_range = "J3:Z56"

    positions = ("QB", "RB", "WR/TE", "WR/TE", "FLEX", "FLEX", "DST")


class LOLSport(Sport):
    name = "LOL"
    sheet_name = "LOL"
    lineup_range = "J3:W999"

    positions = ("CPT", "TOP", "JNG", "MID", "ADC", "SUP", "TEAM")


class MMASport(Sport):
    name = "MMA"
    sheet_name = "MMA"
    lineup_range = "J3:W999"

    positions = ("F",)


class USFLSport(Sport):
    name = "USFL"
    sheet_name = "USFL"
    lineup_range = "J3:W999"

    positions = ("QB", "RB", "WR/TE", "WR/TE", "FLEX", "FLEX", "DST")


class SOCSport(Sport):
    name = "SOC"
    sheet_name = "SOC"
    lineup_range = "J3:W999"

    dub_min_entries = 50
    contest_restraint_game_type_id = 122

    # optimizer — layout confirmed from a real standings file: 2 F, 2 M, 2 D,
    # 1 GK, 1 UTIL = 8 slots.
    positions = ("F", "F", "M", "M", "D", "D", "GK", "UTIL")
    allow_optimizer = True


class SOCShowdownSport(Sport):
    name = "SOCShowdown"
    draftkings_sport = "SOC"

    contest_restraint_game_type_id = 123

    # Showdown roster differs from the classic SOC layout; optimizer stays off
    # (inherits the opt-in default) until confirmed against a real file.
    positions = ("CPT", "FLEX")


SPORT_REGISTRY = _build_sport_registry(iter(Sport.__subclasses__()))
