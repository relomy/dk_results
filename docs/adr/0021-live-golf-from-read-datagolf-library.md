# Live golf comes from read_datagolf as a library dependency

The snapshot feed gets **Live golf** and the **Cut distribution** by calling read_datagolf's `read_datagolf.live` module during the snapshot build. dk_results pins read_datagolf as a git dependency at a release tag, starting with `v0.1.0`. Fetching, parsing, name normalization, **Name corrections** and **Golfer match** logic live in read_datagolf, so the `GOLF` sheet and the snapshot match golfers the same way. dk_results owns only the contract: which fields are emitted, the cut-in-play gate and the 50% match-rate gate. The call is fail-soft. It has a time limit of about 5 seconds and no retries. When it fails, the golf payload leaves out `live_golf` and `live_cut` and the producer logs the reason, so DataGolf never blocks a snapshot.

To make the dependency light, read_datagolf moves its core into one module that depends only on `requests` and `jellyfish`. Google Sheets, Selenium and dfs-common move into an `app` dependency group, which is installed by default in that repo but is not package metadata. So dk_results takes on two small libraries and no second dfs-common pin (read_datagolf pinned `v0.1.3` and dk_results pins `v0.2.0`).

## Considered Options

- **File handoff.** read_datagolf's cron writes a JSON file that the snapshot reads. Rejected:
  - It adds a second schema to keep in step, plus file locking and staleness handling.
  - Data would be up to 20 minutes old (read_datagolf's cron interval) against about 5 with a direct call.
  - The snapshot would depend on another job having run.
- **Merge read_datagolf into dk_results.** Rejected: it brings the sheet CLI, Selenium and its dfs-common pin into dk_results, for a feature that needs about one module.
- **Copy the core into dk_results.** Rejected: two copies of the matching rules and the corrections would drift, and a golfer would match in the sheet but not in the dashboard, or the reverse.
- **Move the core into dfs-common.** Rejected: dfs-common is the shared contest-state library, and DataGolf is used by nothing else. It would also tie read_datagolf's release cadence to a private shared library that both repos pin at different tags.
- **Report Live golf gaps as presence warnings** (ADR-0016). Rejected: a presence warning fails the dashboard prod check, and an unmatched golfer or a DataGolf outage is an expected, external condition, not a producer fault. A blank `live_golf` is visible in the snapshot itself; the dashboard counts the rows without it, and the producer log carries the reason.

## Consequences

- **The snapshot build makes a network call to a third party.** A slow or failing DataGolf costs at most about 5 seconds per feed cycle and leaves live golf out of that snapshot. Because Python `requests` timeouts limit the connect and each read, not the total time, a slow trickle response can take longer. This is accepted for now.
- **Diagnosis is in the producer log, not the snapshot.** Live golf has no presence rules, so why data is missing (fetch failure or time limit, match rate below 50%, each unmatched golfer) is found only in the Pi's feed log. When the match rate is below 50%, only that one line is logged, not each unmatched golfer, so a wrong tournament doesn't flood the log. The snapshot shows only that it is missing, and how each present row was matched (`matched_by`, `dg_id`, and `dg_name` for a non-exact match).
- **DataGolf's fractions are converted.** DataGolf sends probabilities as fractions; the contract carries them as `_pct` percentage points, like every other percentage in the snapshot. The producer converts, rounds and clamps them (the capture has a probability of `1.00000000000003`).
- **More requests to DataGolf.** The feed runs every 5 minutes and fetches once per build only when a golf contest is live. With read_datagolf's own 20-minute cron, DataGolf sees about 15 requests an hour while golf is live, up from about 3.
- **The endpoint is unofficial.** `letzig.datagolf.com/live-model/get-main-data/pga` is DataGolf's public live-model page feed, not its paid API. It can change shape or disappear without notice. Every field is optional in the contract, and the parser treats anything unexpected as a failed fetch. The cost of a change is a period without live golf and a read_datagolf release, never a broken snapshot.
- **A release dependency between repos.** A change to matching or corrections ships as a read_datagolf tag and a pin bump here. Corrections added for the sheet reach the dashboard only after that bump.
- **Republishing.** The dashboard is session-gated, and showing DataGolf's public live-model data there was judged acceptable.
