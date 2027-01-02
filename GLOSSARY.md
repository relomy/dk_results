# dk_results

The language of DraftKings contest tracking: slates and players, contests and
their standings, lineups, and the announcements and snapshot feed built from
them. Module architecture and interfaces live in `docs/MODULES.md`; decisions
live in `docs/adr/`.

## Language

### Slate and players

**Player**:
An athlete available for selection in a contest slate, with a sport position, salary, and contest performance data.

**Competition**:
One real-world game or event in a draft group, as DraftKings models it, with a home team, an away team and a start time. Golf has a single Competition, the tournament, with no opponent.

**Matchup**:
A player's opponent in their Competition, relative to the player's team ("vs. X" at home, "at X" away). It stays the same for the whole slate. A Competition with no opponent has no Matchup.

**Game status**:
The current state of a player's Competition (pre-game, in progress, finished). It replaces the matchup in the sheet's Matchup column once the game starts; the sheet's conditional formatting depends on that. A paused game (Delayed, Suspended) is still *in progress*; a game moved off the slate or called off (Postponed, Cancelled) counts as *finished*, alongside Final. A **locked** slot (a player DraftKings hides until their game starts) is always *pre-game*: remaining, never in play or finished. Golf players have no Game status (only the tournament name), so golf has no ownership remaining or ownership in play.
_Avoid_: "game info". That's DraftKings' raw salary-CSV column: it holds a Matchup before the game and a Game status after.

**Game state**:
The snapshot's `games[].state` for one Competition: `upcoming`, `live`, `final` (DraftKings `CompetitionOver` or `ScoresOfficial`) or `unknown` for any other or missing value. It comes from the draftables payload's Competition, not from a player's game-info text. It differs from **Game status**: Game status is the per-player text that drives the sheet and the remaining metrics (and treats Postponed or Cancelled as finished, and paused games as in progress), whereas Game state is a coarse per-Competition value in which `final` means play is over, not that scores are official: `CompetitionOver` is finished but unofficial. A live NBA or NFL Competition may also carry its minutes remaining, read from its own clock rather than from any Scorecard's **PMR**.
_Avoid_: "game status" for `games[].state`.

**User**:
A named contest participant represented in standings, associated with one submitted lineup.

**Lineup**:
A user's roster of player assignments for a sport variant. Each slot is either associated with a known `Player` or is explicitly locked before that player's identity is available (DraftKings hides another user's player until their game starts, so a locked slot has no name, salary or ownership); an ordinary unresolved player reference makes the lineup invalid.

**Captain**:
The one Showdown roster slot whose player scores 1.5× points and costs the salary of the player's own Captain **Slot listing**: DraftKings' published price, never computed from the UTIL/FLEX price. The other five slots are FLEX in NFL Showdown and UTIL in NBA Showdown.
_Avoid_: CPT as a standalone term (it is the slot code, not the concept).

**Captain ownership**:
The share of a contest's entries that used a player as **Captain**, in percentage points (`captain_ownership_pct`). The player's total ownership includes it. Published only for a contest with a Captain slot, once its standings carry ownership.

**Base points**:
A player's fantasy points before the slot multiplier, as the pool, `SlotPlayer.fpts` and `value` report them. DraftKings lists a Captain's points at 1.5× rounded half-to-even to 2 decimals; the base is the player's FLEX or UTIL row, or, for a player held only as Captain, the unique 2-decimal number that rounds to the Captain value (`base_points`). A VIP's Captain slot still publishes its multiplied points.

**Slot listings**:
The salary file's rows kept per roster slot, so a slot resolves to its own salary and draftable ID. DraftKings lists every Showdown player twice, once priced for the Captain slot and once for UTIL/FLEX; the pool keeps one row per person at the UTIL/FLEX price, and the slot listings answer "which listing is this player in this slot" (`listing`) and "which listing is this draftable ID" (`owner`). A classic sport has one listing per player, whatever the slot. A Captain slot whose player has no Captain listing takes the UTIL/FLEX listing.
_Avoid_: entry for a listing (an entry is a user's contest entry).

**Scorecard**:
DraftKings' per-entry roster readout (`/scores/v2/entries/{draft group}/{entry key}`): one row per roster slot, each carrying the player's live points, stats summary, real-time projection, value icon and time remaining, plus the player's `draftableId`. Fetched per tracked VIP, and per **Extra lineup**. Only the slot's identity (which entry holds it) is the entry's; every other field is a player fact, the same in every entry. A locked slot carries no player facts.
_Avoid_: treating its per-player fields as lineup facts.

**Extra lineup**:
A non-VIP entry's **Scorecard**, fetched only for the stat lines of players no VIP holds: while the contest is live, and once after it completes. Module: `stat_lines/`.
_Avoid_: treating its projection, PMR or value icon as current (they are not used).

**PMR**:
Players minutes remaining: the game minutes left across a lineup's players. At lineup level it is a sum (a VIP's `pmr` in standings); on one scorecard row it is one player's minutes remaining, with `timeRemainingUnit: "PMR"`. Zero means the player's game is finished.
_Avoid_: **Game status** (the state of the Competition, not minutes).

### Lobby and draft groups

**Lobby feed**:
The anonymous DraftKings lobby payloads for a sport: upcoming contests with their draft groups, and in-progress contests. Read without authentication (ADR-0009). Distinct from `ContestResultsPort` (authenticated, one contest's live readouts).
_Avoid_: lobby row (that is a single `Contest`).

**Contest**:
The parsed DraftKings *lobby row*: a frozen value validated once at the DraftKings-payload boundary and passed inward unchanged. Module: `domain/contest.py`.
_Avoid_: ContestStandings (parsed salary/standings CSVs, not the lobby row); ContestDatabase (stored SQLite contest rows, not the lobby DTO).

**Draft Group Filter**:
The single owner of the sport-specific rules for which draft groups a sport plays: tag, game type, suffix, start window, and, for NFLShowdown, **Overlapping Showdowns** in place of the tag and start window. NFLEarly takes its slate whether or not it is tagged `Featured`. Module: `lobby/draft_group_filter.py`; see ADR-0012, ADR-0017 and ADR-0023.

**Featured draft group**:
A raw DraftKings draft group whose `DraftGroupTag` is exactly `Featured`.

**DraftKings sport**:
The sport DraftKings files a `Sport` class under: `GOLF` for every golf class. Published as `draftkings_sport`.
_Avoid_: sport code, sport family.

**Featured Showdown**:
A **Featured draft group** whose game type is Showdown. It is one **Competition**, a single game, so it is never a multi-game slate. DraftKings tags at most one per game window.

**Overlapping Showdowns**:
Two Showdowns whose starts are close enough that both games may be in progress at once: less than 3 hours 15 minutes apart. Module: `lobby/showdown_overlap.py`; see ADR-0023.

**Start window**:
A half-open time-of-day range `[start, end)` in ET that a sport accepts for a draft group's start. A sport may have several windows; a sport with none accepts any start time. No sport sets one today: NFLShowdown now goes by **Overlapping Showdowns**. See ADR-0017 and ADR-0023.

**Start-time bucket**:
A group of lobby contests sharing a calendar date and the same displayed local start time at `HH:MM` precision. Used by the `dkcontests` report to distinguish same-day slates without affecting contest selection or persistence.

### Standings and cashing

**Completed-contest fill**:
The completed contest that stands in for a sport with no live contest, or a just-started one without live data, in the snapshot feed: the sport's primary `COMPLETED` contest (the **Live pick** rule) whose `completed_at` is inside the completion window (18 hours). Live data for a contest in the same sport always wins. Its DraftKings responses are cached, since they no longer change (ADR-0015). Module: `feed/live_selection.py`.

**Recent results**:
`results/recent.json`: every primary contest that finished in the last 30 days and has a saved standings file, with every entry's rank, points and payout, no top-500 limit. Unlike the **Completed-contest fill** (one contest per idle sport, 18 hours), it keeps the whole 30 days. Only a contest whose standings are final (no entry has time remaining) is published; one that is not, or that fails, is tried again on the next run, for two days after it completed. The snapshot feed updates it after its normal upload, and a failure there never stops the upload or changes `latest.json`. Not an envelope: see `docs/snapshot-schema/recent-results.md`. Module: `feed/recent_results.py`.

**Contest replay**:
`results/replay/<contest_id>.json`: a completed contest's history for each VIP, step by stored snapshot, built by `contest_replay.py` apart from the snapshot feed. Its **turning points** are the steps where a VIP's margin over the **Cash line** crossed it or moved most. `results/live-replay/<contest_id>.json` is the same file for a contest still running (`live: true`), built by `live_replay.py`. The **replay list**, `results/replays.json`, names every contest with a replay file and each VIP's final **margin** (points minus the Cash line at the last step) and rank; both jobs keep it. See `docs/snapshot-schema/replay.md`. Module: `contest_replay/`. The **replay GIF** is its animated picture, posted to Discord once when the live file is final, for a contest with a results message and at least one VIP in the cash at the end (level with the cash line counts). Module: `replay_gif/`.

**ContestStandings**:
The data structure produced by parsing a DraftKings contest's salary and standings CSVs. Owns players, users, VIP list, cash line, and non-cashing stats. Contest metadata (`contest_id`, `name`) stays with callers. Module: `domain/contest_standings.py`.

**FetchedContest**:
One contest's DraftKings data, downloaded and parsed once per run: its sport, its `ContestRow`, the `ContestStandings` (with its slot listings) and its VIP lineups (none when their fetch failed). The snapshot collector and the sheet writer both read it, so a feed run fetches each sport once. Chosen by the caller, built by `fetch_contest(sport, contest)`, which never queries the contest DB. Module: `contest_fetch.py`.
_Avoid_: calling it the processor's or the collector's result; it belongs to neither.

**Remaining salary**:
The salary cap minus the salaries of a lineup's revealed players. DraftKings reveals a player when their game starts, so mid-slate this is the unspent budget *plus* the salary of players who haven't started yet (mostly the latter); once every game has started it is exactly the unspent budget. Part of the `User` domain state.
_Avoid_: reading it as unspent money mid-slate, or as all salary still to play (in-progress players are already subtracted); **Average salary remaining** (a contest-level figure over unfinished slots).

**Cashing**:
An entry has a positive realized payout; having payout data alone does not make it cashing. Payout is decoded in one place. Module: `draftkings/leaderboard.py`.

**Equal share**:
What one paid place of a double-up is worth in **Recent results**: total prizes divided by paid places. Entries tied at a rank split the shares of the paid places they cover. An entry ranked below the last paid place gets 0; that is a payout claim made by **Recent results**, unlike **Non-cashing**, which is a positional fact and no payout claim.

**Weekly recap**:
A Discord post of awards for the **recap group** over one Tuesday to Monday week of completed double-ups. The group is listed in `recap_group.yaml`, is not the VIP list, and the post calls it **the crew**. The awards are Best lineup, Most copied, Sweatiest cash, Closest miss, Lone wolf and "Cashed". Module: `weekly_recap/`.

**Recap result**:
One lineup the **recap group** entered in one contest; friends who entered the same lineup share it. It wins at most one award, and **cashed** means it ranked inside the paid places, a tie across the last one included (a position, unlike **Cashing**).
_Avoid_: **Recent results** (the feed's per-VIP list).

**Cash line**:
The last paid position and its score in a contest's standings. A positional/scoring cutoff, not a realized-payout fact. Owned by `ContestStandings`; see ADR-0011.
_Avoid_: conflating with **Cashing**: it marks the cutoff, not whether an entry's payout is confirmed.

**Projected cashing**:
A tracked VIP's standings row sits at or above the current **cash line** (`rank <= cash line rank`), as of the last `SportProcessor` poll. A provisional estimate shown in the bot's `!live` and `!contests` commands once points come in (ADR-0010), computed at read time. Distinct from **Cashing**, the realized-payout fact. See ADR-0011.

**VipCashStatus**:
One tracked VIP's own standings row (name, rank, points) in one contest, as of the last poll. See ADR-0011.

**Standings cash snapshot**:
The cash line and complete `VipCashStatus` set published by one `SportProcessor` poll and read together by `ContestDatabase`. Its write is one transaction and its read is one SQL statement, so consumers cannot combine polls. See ADR-0011.

**Non-cashing**:
A standings row ranked below the **cash line** (`rank > positions_paid`), as of the last standings parse. Decided by rank alone: rows tied with, or scoring above, the cash line's score but inside the paid positions are never non-cashing. A positional fact, the counterpart of the cash line; it is *not* the negation of **Cashing** (an entry can be non-cashing with no payout data).
_Avoid_: "not cashing" as a payout claim.

**Ownership remaining**:
The summed ownership of an entry's players whose games are not finished (see **Game status**). Pre-game and in-progress players both count.

**Field remaining**:
The mean **ownership remaining** across every entry in a contest's standings. The baseline a VIP's ownership remaining is compared against.
_Avoid_: watchlist total (the mean over the top-remaining-ownership subset, biased upward).

**Ownership in play**:
The summed ownership of a VIP's players whose games are in progress, including paused (Delayed, Suspended) games. Excludes pre-game and finished players, unlike **ownership remaining**.

**Uniqueness delta**:
**Field remaining** minus a VIP's own **ownership remaining**. Positive means the VIP's still-live players are less owned than the field's, so the VIP is more unique.

**Average salary remaining**:
The mean salary of every unfinished lineup slot whose player is known, across all entries in a contest, weighted by slot. Locked slots (salary hidden) are left out. A contest-level figure, not per VIP.
_Avoid_: **Remaining salary** (one user's cap minus their revealed players' salaries).

### Sheets

**Sheet tab**:
The Google Sheet tab a sport writes its standings and VIP lineups to, named by `Sport.sheet_name`, the only source of truth (the sheet factory, `DfsSheetService` and the Discord sheet link read it). `None` means no tab: the sport is still selected for the snapshot but writes nothing and shows no sheet link.
_Avoid_: deciding tab existence from `lineup_range` or `sheet_gids.yaml`.

**Format plan**:
The cell number formats a values-builder returns with its value grid, written with the values on every write so the sheet's formatting heals itself rather than relying on formatting set once by hand. Modules: `domain/dfs_sheet_domain.py`, `domain/contest_standings.py`.
_Avoid_: applying a `NumberFormat` in a separate write call; values and formats go in one write.

## Topic pages

Terms used mainly in one area live on that area's page:

- [Lineup optimization](docs/glossary/lineup-optimization.md): The Optimizer, its LP solver port, the Slate of Candidates it solves, and roster-slot eligibility.
- [Workflows and storage](docs/glossary/workflows-and-storage.md): The live-sport workflow and the SQLite contest store.
- [Runtime configuration](docs/glossary/runtime-configuration.md): How executables load `.env` and build their runtime settings.
- [Contest completion & notifications](docs/glossary/contest-completion-and-notifications.md): Contest milestones, announcement dedup and VIP presence.
- [Snapshot feed to the dashboard](docs/glossary/snapshot-feed.md): The snapshot pipeline, artifact and object store the dashboard reads.
- [Live golf](docs/glossary/live-golf.md): DataGolf in-tournament state and golfer matching.
