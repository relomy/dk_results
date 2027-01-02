# Consolidate Discord announcement formatting into one shared builder

Discord contest messages formatted inconsistently depending on which part of the system sent them: `lobby/formatting.py`, `completion_processor.py` (warning/live/completed and soft-finish), `notifications/bonus_announcements.py`, and inline formatting in `bot/discord_bot.py` each owned their own layout, so an emoji, a sheet link, or a bulleted-vs-flat structure could drift independently per call site.

`discord_announcements.py` now owns the shared chrome (sport emoji, header line, bulleted detail lines, inline sheet link) for all 6 push-notification kinds — contest-warning, live, completed, soft-finish, bonus-achievement, double-up-found — via one `build_*` function per kind. Each builder accepts only the fields relevant to its kind (bonus-achievement has no sheet link or entry fee; double-up-found has no relative-time field); nothing is forced to emit a placeholder for a field it doesn't have. `DISCORD_ROLE_MAP` and the canonical `SPORT_EMOJI` table relocate here too, alongside the chrome that reads them, rather than staying isolated in their own modules (`discord_roles.py`, and duplicated copies in `bot/discord_bot.py` and `cli/update_contests.py`).

The double-up-found builder keeps its existing gate, unchanged: a sport absent from `DISCORD_ROLE_MAP` gets no announcement sent at all, not just a missing role mention. This was confirmed during design to be intentional, existing scope — not a bug to fix.

Existing milestone wording (`"Contest starting soon (Nm)"`, `"Contest started"`, `"Contest ended"`, soft-finish's `"(updated)"` marker) is preserved verbatim, per the spec's wording-preservation clause, which names exactly these four milestone prefixes. Bonus-achievement and double-up-found are not in that list, and the spec separately asks (User Stories 5 and 6) for both to adopt "the same visual chrome (sport emoji, header style)" as the milestone kinds "even though" — for bonus-achievement — "they don't include a sheet link or entry fee," and so that double-up alerts "don't look like a leftover one-off format." Reformatting their message text is what those two stories ask for, not an exemption invented after the fact. The double-up-found builder still keeps every informational field the old one-liner carried (contest name, date, entry fee, entries) — it drops no data, it only reassembles it under the shared header/bullet chrome and adds the DK link the other five kinds already carry.

`CompletionProcessor`'s formatting methods now delegate to the shared builder instead of assembling text inline.

The interactive bot commands (`!contests`, `!live`, `!upcoming`) keep their own terser, synchronous-reply format — they are not broadcast announcements — but now pull `sport_emoji`/`sheet_link` from the shared module instead of a second, independently-maintained copy.

**Update (issue #133):** the above paragraph's scoping-out of `!contests`/`!live` is reversed for those two commands specifically. They now render through `build_milestone_announcement(prefix="Live", ...)`, the same builder the four automated milestone announcements use, instead of their own bespoke text — so an operator glancing at `!live` sees the same chrome as the automated "Contest started" push for that contest, rather than a third, differently-laid-out format. `!live`'s multiple per-contest blocks join with a blank line, matching `build_double_up_found_announcement`'s existing multi-contest join. The original terseness rationale is judged to matter less than that consistency for these two commands. `!upcoming` is unchanged and keeps the original terse rationale — it stays a dense, one-line-per-sport digest, not migrated to the bulleted chrome.

That reversal also gave `build_milestone_announcement` a new optional `vip_presence` keyword (`"present"` / `"absent"` / `None`, default `None`), rendered as a trailing `⭐ VIP: ...` bullet only when set. `!contests`/`!live` populate it from the VIP-presence verdict already cached in `contest_vip_presence` (via `NotificationStore.get_presence`) — no new DraftKings call. The four automated announcements that already gate on presence (warning, live, completed, soft-finish) leave it unset, so their wording is unchanged.

`lobby/formatting.py`'s `format_discord_messages` is a named exception, deliberately left outside this consolidation: it is not a Discord announcement at all, it feeds `logger.info(...)` in `cli/find_new_double_ups.py` for local operator visibility, and its output never reaches a Discord subscriber. The subscriber-facing double-up-found message goes entirely through `build_double_up_found_announcement`. Since this spec's problem statement and user stories are about what subscribers read on Discord, an internal log line carries no wording-consistency stake and stays a separate, one-line formatter rather than being folded into `discord_announcements.py`.

Named `discord_announcements.py` rather than a `discord/` package, deliberately deviating from the module name proposed during design: `tests/conftest.py` puts `src/dk_results` directly on `sys.path`, so a same-named `discord` package there would shadow the real, pip-installed `discord.py` library that `bot/discord_bot.py` imports (`import discord`, `from discord.ext import commands`). A flat module avoids the collision without changing the seam.

Out of scope, per the originating spec: `DiscordRest`/`WebhookSender` transport behavior (chunking, retries, bot-token vs. webhook), and the pre-existing duplicate `0009-*` ADR numbering collision (unrelated, not fixed here).

## Update: log formatter relocated (2026-12-10, issue #327)

`lobby/formatting.py` (named above) was deleted on this branch. Its `format_discord_messages` is now the private `_format_new_double_ups_log` in `src/dk_results/cli/find_new_double_ups.py`, which still feeds the same `logger.info(...)` call. It remains a separate, log-only, one-line formatter, so this ADR's decision is unchanged.

## Update: duplicate 0009 numbering resolved (2026-12-10, issue #336)

The duplicate `0009-*` collision noted above is resolved. The runtime-bootstrap ADR was added later (2026-09-06, `ec7fb93`) than the lobby-reads ADR (2026-09-05, `a3dbd7e`), so it moved to `0020-runtime-bootstrap-at-executable-boundaries.md`. `0009-lobby-reads-are-unauthenticated.md` keeps its number. `tests/test_adr_numbering.py` now fails if two files in `docs/adr/` share a numeric prefix.

## Update: contest alert text (2026-12-24)

The user approved a new layout for the pushed contest alerts. It amends the decisions above as follows:

- **Prefix.** The soft-finish header gains a leading `🏁`. The four milestone wordings, including `(updated)`, are otherwise still verbatim. Nothing matches on the header text: deduplication uses the stored notification event.
- **Start time.** Only an alert sent before the start shows it, as `Thu 8:15 PM ET (⏳ 13m)`. Stored starts are naive system-local time, so they are converted to Eastern before being labelled.
- **Links.** The milestones end with one line, `🔗 DK | 📈 Dashboard | 📊 Sheet`, without the contest ID or sport name. A link that is not configured is left out; `Sheet: n/a` is gone from these alerts.
- **Soft-finish.** Results come first: scores, places paid, each cashed VIP (rank, score, margin, payout), then VIPs who missed. A fact the data cannot support is left out. The stored event key still hashes only the scores and the cashed VIP set, so the added facts never cause a resend.
- **Names.** `escape_name` neutralizes markdown and mentions in VIP and contest names in every pushed kind. `DiscordRest`, which carries only the milestones, also sends `allowed_mentions: {"parse": []}`. The double-up alert goes through `WebhookSender` and keeps its role ping.

This partly undoes the issue #133 update: `!contests` keeps the previous text through its own `build_live_reply`, and `!live` is unchanged, because the approval covered pushed alerts only. `build_milestone_announcement` no longer takes `vip_presence`.

## Update: bot reply cards (2026-12-25, issue #454)

The user approved a card layout for the `!upcoming`, `!live` and `!contests` replies. It replaces the text those three kept under the original decision, the issue #133 update and the update above: `!upcoming` is no longer terse text, and `!live` and `!contests` share one builder again.

- **Where.** `build_upcoming_cards` and `build_live_cards` return `Card` values (title, text, colour). `bot/discord_bot.py` only turns each `Card` into a regular embed in its own message, so the scheduled jobs that import this module do not load `discord.py`. `build_live_reply` and `dk_and_links_parts` are gone. The pushed alerts stay plain text, unchanged.
- **One card.** `!live` puts every live contest in one "Live contests" card. This replaces the one card per contest in the issue, after a test on a phone. `!contests` uses the same card for its one contest.
- **Times.** Starts are converted from naive system-local time to Eastern, and the countdown is a Discord relative timestamp, so it stays correct when read later.
- **Criteria.** `!upcoming` lists a sport with no contest meeting its criteria under "No qualifying contest yet" instead of marking it "(failed criteria)". It replies "No upcoming contests." instead of staying silent.
- **Facts.** The cash line and places paid appear once per contest. VIP presence shares that line, and shows only while no VIP has a score. A fact or link the data lacks is left out.
- **Limits.** A full card continues in another one, so nothing is dropped. `!live` splits between contests, and inside one only when it alone is too long.
- **Names.** VIP names go through `escape_name`. Contest names are link text, where Discord shows a backslash literally, so they get none: balanced square brackets stay, and brackets that could break the link become round ones. Mentions are broken in both, and the bot sends every reply with no mentions allowed.

## Update: no scores yet in the live card (2026-12-25, issue #456)

Just after a contest starts everyone is tied at 0, so every rank is a paid one and the live card showed every VIP as cashing. This amends **Facts** above. While the stored cash line is 0 and no stored VIP row has a nonzero score, the card leaves out the cash line, points, ranks and cashing marks, and names the VIPs instead: `⭐ **VIP one**, **VIP two** entered, no scores yet`. Any nonzero score, including a negative one, brings the scores back. Cached VIP presence shows only while no VIP row is stored. The card builder decides this when it reads the snapshot; stored data is unchanged.

## Update: module split into a package (2026-12-25)

`discord_announcements.py` reached the token budget and is now the package `discord_announcements/`: `announcements` (pushed kinds), `reply_cards` (bot replies) and `chrome` (what both share). Callers still import from `dk_results.discord_announcements`, and no text changed. The reason above for not naming it `discord` still applies.

## Update: contest end edits the soft-finish message (2026-12-26)

The user approved a change to what a finished contest sends. It amends the decisions above:

- **Headings.** `⏳ Contest soft-finished` (with `(updated)` as before) and `🏁 Contest ended`.
- **Unchanged results.** A completed contest whose top score, cash line and cashed VIPs match its latest soft-finish has that message edited: the ended heading, the same layout and links, the final figures. An edit alerts no one, which the user accepted.
- **Changed results.** A new "Contest ended" message carries the full final results, so there is an alert. The soft-finish message stays as it was.
- **Unusable standings.** Standings that cannot be fetched, are unfinished, lack a score or show no cash payouts are unusable. Only the heading is edited. A "Final standings unavailable" line was rejected.
- **Links only.** The milestone "Contest ended" message is sent for a cancelled contest, a soft-finish with no stored message ID or split over several messages, a failed edit, and a failed results post (a timed-out post that was delivered can then appear twice). It still needs an earlier "live" notification; editing a soft-finish message does not. When a send fails (the links-only message too, or an edit or results post with no "live" notification), later runs retry by the same rules for up to 2 hours after the contest was first seen ended, then log a warning and stop.

**Amended 2026-12-28:** `!upcoming` shows the contest the starting-soon alert follows, with the VIPs saved for it. A contest with a saved VIP is listed with the qualifying ones whatever its entry fee. The other heading now reads "Below the usual minimum", because a qualifying contest may be listed for a later day.

## Update: replay GIF (2026-12-30)

A seventh pushed kind, `build_replay_gif_announcement`, is the short text sent with a contest's replay GIF: header `🎞️ Contest replay` and a `🔗 DK | 📈 Replay` line. It goes through `DiscordRest`, so it pings nobody.

## Update: one results message per contest (2026-12-31)

The user approved that each contest leaves one results message, the latest. This amends the "Changed results" decision in the 2026-12-26 update, which left the soft-finish message as it was. An `(updated)` soft-finish, or a `Contest ended` with changed results, is posted first, so there is still an alert, and the message it replaces is then deleted. Unchanged results are still edited in place. The old message stays when the new one has no known id (the post failed or was split) or could not be saved, and a failed delete is only logged. The links-only `Contest ended` carries no results, so it replaces nothing.

## Update: every draft group today in `!upcoming` (2027-01-02, issue #540)

This amends the 2026-12-28 amendment. Beside the contest the starting-soon alert follows, `!upcoming` lists one contest for each other draft group locking today that meets the sport's criteria or has a saved VIP, such as a second NFL Showdown. The alerts still follow one contest per sport.
