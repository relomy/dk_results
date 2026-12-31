# The upcoming contest is published beside `sports`, not inside it

The "starting soon" alert links the dashboard to a contest that has no live data yet, so the feed names it: `upcoming_contests`, a top-level section keyed like `sports`, one entry per sport. It is read from the contest database and the saved VIP scans alone, with no DraftKings call, and it is the contest `pick_upcoming_contest` gives the alert. A snapshot with only this section is published. This reverses the choice in issue #196 to publish nothing when no contest is live or recently completed.

A sport payload promises players, a primary contest and its standings, none of which exist before the start. Putting the entry there meant making `primary_contest` optional (a breaking change) or publishing empty payloads that the deployed dashboard would render as a contest. A separate optional section is an addition that older readers ignore.

The producer keeps no state, so "until live data is published" is judged within each run: a sport's live pick that started less than 3 hours ago and whose standings cannot be read holds the sport's entry ahead of the next upcoming contest. It leaves the section in the run that publishes it under `sports`. If another contest of the sport is the live pick, the started one is never published and its entry goes at once.

## Consequences

- With contests listed ahead, the feed uploads a snapshot every run, including overnight and between slates.
- Past 3 hours without standings, the entry is dropped: that is an outage or a postponement, not a wait for first scores. A run with nothing fetched then publishes nothing, so the last snapshot stays, until the contest is 24 hours past its start; after that it no longer holds back upcoming contests. An unreadable completed contest also holds the last snapshot when nothing else was fetched.
- While a started contest is waiting, a later contest of the sport that gets its own alert is not listed.
- The same window applies to a transient failure early in a contest already published: that run shows it as waiting.
- `vips` comes from the saved scans, which cover contests locking today (Eastern), so a later day's contest has none yet.
