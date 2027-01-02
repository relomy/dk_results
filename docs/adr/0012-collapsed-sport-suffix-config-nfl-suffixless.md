# Collapse Sport suffix config to one field; NFLSport is suffixless-only

`Sport` used to express suffix matching across two independently-defaulting
fields: `suffixes: tuple[str, ...] = ()` and
`allow_suffixless_draft_groups: bool = True`. `_passes_suffix`'s fallback for
an empty `suffixes` tuple was "accept any suffix" — a fail-open default. That
shape let `NFLSport` (suffixes unset, `allow_suffixless_draft_groups`
inherited as `True`) claim every real Classic-gameType draft group DraftKings
publishes, suffixed or not — `(Afternoon Only)`, `(Thu-Mon)`, `(Sun-Mon)`,
`(Early Only)`, `(Afternoon Turbo)` — the same shape of leak that produced the
Showdown/Tiers `LineupParseError` crash loops fixed by restraining
`contest_restraint_game_type_id` in #144, just on the suffix axis instead of
the game-type axis. `NFLAfternoonSport` had the same gap in miniature: its
`(Afternoon Only)` pattern had no game-type restraint, so it would also have
claimed Tiers (`gameTypeId=51`) and Snake (`gameTypeId=189`) draft groups
sharing that suffix text.

`Sport.suffixes` is now the single field: `tuple[str | None, ...] | None`.

- `None` — unconstrained: any suffix, or none, passes (today's prior default).
- `()` — must be suffixless.
- `(p1, p2, ...)` — suffix must match one of these patterns; suffixless
  rejected.
- `(None, p1, p2, ...)` — suffixless OR one of these patterns.

`NFLSport.suffixes = ()`: suffixless-only (since amended to also accept a single
weekday label; see the #461 update below), so a Showdown/Tiers/Snake/Afternoon
contest can never be selected as the live "NFL" contest by suffix alone.
`NFLAfternoonSport` keeps its `(Afternoon Only)` pattern and gains
`contest_restraint_game_type_id = 1`, scoping it to Classic the same way
`NFLSport` was scoped in #144. `NFLShowdownSport`'s existing
suffixless-or-pattern behavior is preserved exactly as
`(None, r"\(\w{2,3} @ \w{2,3}\)", r"\([A-Za-z0-9 .'-]+\)")`. Every other
`Sport` subclass keeps the new default (`None`), a no-op migration.

`_passes_suffix` no longer has an implicit fail-open branch: an empty
`suffixes` tuple now means "reject every suffixed group," not "accept any
suffix." A future `Sport` subclass can no longer reintroduce this class of
leak by leaving `suffixes` unset to `()`.

Deferred: the Golf cluster (`GolfSport`, `PGAMainSport`, `PGAWeekendSport`,
`PGAShowdownSport`, `WeekendGolfSport`) has the same shape of gap — none set
`allow_suffixless_draft_groups`, so all were suffixless-open — but there was
no live PGA slate to verify real suffix/`gameTypeId` combinations against
when this was written. Left as unconstrained (`None`) pending a follow-up
spec with live data. Also deferred: tracking `(Thu-Mon)`, `(Sun-Mon)`,
`(Early Only)`, or `(Afternoon Turbo)` NFL contests under any sport —
`NFLSport` rejects them outright and nothing else claims them; that is
intentional for now, not an oversight.

## Update: golf cluster settled (2026-12-13, issue #373)

The deferred golf note above is settled by ADR-0022: one `Sport` class per golf contest kind (`GOLF`, `PGAWeekend`, `PGAShowdown`), each with a real suffix filter. `PGAMain` and `WeekendGolf` are deleted.

## Update: NFL accepts a single-weekday label (2026-12-25, issue #461)

`NFLSport.suffixes` is now `(None, r"^\((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)\)$")`: a slate with no label, or whose whole label is one weekday in parentheses such as `(Fri)` (Christmas Day) or `(Thu)` (Thanksgiving). DraftKings labels these main slates when they are not on the usual Sunday, and `suffixes = ()` skipped them. Featured and Classic (game type 1) still apply, so the `(Sat)` labels on game types 51 and 189 stay skipped.

Every other label stays out:

- `(Sat-Mon)` and other day ranges start with the same slate as the `(Sat)` slate, so tracking both would duplicate it.
- `(Sun Only)` and other labels with extra words: an unlabelled slate that started the day before was already tracked.
- `(Afternoon)` overlaps the `(Thu)` slate; `(Afternoon Only)` still belongs to `NFLAfternoonSport`.

## Update: Early Only is tracked (2027-01-01, issue #527)

`(Early Only)` is no longer deferred: `NFLEarlySport` takes it, with the Classic restraint and the same minimums as `NFLAfternoonSport`. It has no Sheet tab.

DraftKings leaves the `DraftGroupTag` of this slate empty (lobby read for Sunday 2027-01-03), so the Featured rule would skip it whatever its suffix. `Sport.requires_featured_tag` is `True` by default and `False` only for `NFLEarlySport`; what every other sport selects is unchanged. The suffix pattern is anchored, so only the exact label `(Early Only)` passes.

`(Thu-Mon)`, `(Sun-Mon)` and `(Afternoon Turbo)` stay untracked.
