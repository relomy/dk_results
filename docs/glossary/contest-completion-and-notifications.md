# Contest completion & notifications

Part of the [glossary](../../GLOSSARY.md); terms shared across areas live there.

**CompletionProcessor**:
The workflow that advances each tracked contest and announces its milestones (warning, live, completed, soft-finish), and owns when a milestone announcement is suppressed (ADR-0008). Module: `completion_processor/` (package).

**Notification event**:
The identity of a single announcement about a contest, used to keep announcing idempotent. One per milestone: starting-soon warning, live, completed, soft-finish.

**NotificationStore**:
Persistence that keeps a milestone from being announced twice, keeps each contest's latest results message, tracks "Contest ended" announcements still to send, caches VIP presence, and saves each contest's VIP names. Module: `persistence/notification_store.py`.
_Avoid_: ContestDatabase (owns contest rows, not notifications).

**Warning schedule**:
The per-sport list of "minutes before start" at which a starting-soon warning fires, with a default.
_Avoid_: cron interval (schedules the run itself, not the warning).

**Soft-finish**:
The state where a live contest's scoring is effectively final though DraftKings has not marked it COMPLETED; triggers a VIP-cash summary. A later summary, or completion with changed results, posts a new message and then deletes the older one; completion with unchanged results edits it (ADR-0010).
_Avoid_: completed / CANCELLED (DraftKings' own terminal statuses).

**Results message**:
The message with a contest's VIP results: the soft-finish summary, or the "ended" one with final results. It links the replay when there is one. The links-only "Contest ended" message is not one.

**Missed**:
In a soft-finish announcement, a tracked VIP who entered the contest and scored below the cash line. Listed only when the leaderboard shows every paid row and the entered VIPs are known, from the whole field or a usable standings poll.
_Avoid_: a VIP merely absent from the visible rows; a non-cash (ticket) winner.

**VipPresence**:
The oracle answering whether *any* tracked VIP is entered in a contest, returning a presence verdict. Reads the persisted standings poll when it has a cash line (ADR-0018), else short-circuits an entrant-page scan at the first tracked VIP found. `present_vips` returns which configured names the last usable standings poll found. Module: `notifications/vip_presence.py`.

**Presence verdict**:
A VipPresence result: `present`, `absent`, `unknown`, or `unknown_capped`. `unknown_capped` is a distinct variant of `unknown`: the entrant-page cap was hit before a conclusive read (the field is too large to scan), not a transient failure. Which verdicts suppress an announcement differs by milestone; see ADR-0008.

**VIP scan**:
The names of the tracked VIPs entered in a contest that locks today (Eastern), with when they were read and whether the whole entrant list was. A read that was cut short or failed and found nobody is unknown, not absent. Modules: `notifications/vip_scan.py`, `persistence/notification_store.py`.
_Avoid_: **Presence verdict** (whether any VIP is entered, without names).

**Upcoming pick**:
The one contest per sport that the starting-soon warning and `!upcoming` are about: of today's (Eastern) contests still to start, taken qualifying first and then by start time, fee and size, the first with a VIP in its **VIP scan**, else the first. A later day's contest is picked only when none is left today.

**ContestResultsPort**:
The seam through which the completion workflow reads one contest's live DraftKings readouts (state, entrants, leaderboard) by `dk_id`.
_Avoid_: Lobby feed (the anonymous per-sport listing of new contests); stored contest state (the `ContestRow` from `ContestDatabase.get_contest_by_id`).

**Announcement**:
The shared visual chrome (sport emoji, header line, bulleted detail lines, links line) every push notification renders through. Module: `discord_announcements/announcements.py`. See ADR-0010.
_Avoid_: Notification event (the dedup identity, not the message text); reply card (a bot command's answer).

**Reply card**:
One embed of a `!upcoming`, `!live` or `!contests` reply. Module: `discord_announcements/reply_cards.py` (`Card`). See ADR-0010.
_Avoid_: Announcement (a pushed plain-text message).

**Qualifying contest**:
A contest that meets its sport's criteria: the minimum entry fee and the name keyword. `!upcoming` lists a pick that misses them and has no saved VIP under "Below the usual minimum". A saved VIP outranks the minimum entry fee in the upcoming and live picks.

**Followed VIP contest**:
A contest marked (`contests.vip_followed`) because it was the **Upcoming pick** with a saved **VIP scan** name when it locked. The mark moves with the pick until then, at most one unlocked contest per sport, and never changes after. Module: `persistence/vip_follow.py`.

**Live pick**:
The sport's one followed contest among those started and not completed, also called the primary live contest: the sheet, snapshot feed, `!live`, `!contests` and the live and soft-finish alerts all use it. **Followed VIP contests** come first, the newest Eastern start day then the earliest start, so the sport stays with one until it finishes; else the highest fee at or above the minimum, then the highest below it. The **Completed-contest fill** and **Recent results** apply the same preference, except that of a day's followed contests they take the one that finished last, and none while one is unfinished. Module: `persistence/contest_selection_reads.py`.
_Avoid_: Upcoming pick (the choice before lock).
