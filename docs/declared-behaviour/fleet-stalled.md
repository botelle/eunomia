### bin/fleet-stalled

declared

**Purpose.** Meant to run on a schedule: scans every enrolled repository
and pages once for each open pull request stuck unreviewed (CI green,
never reviewed), with a stale review (a review predates the current
head), with a stale-base failure (CI red only because the base branch
moved on and is itself green), or genuinely red. It never rebases,
dispatches a review, or comments — it only detects and pages. A sixth
state, `failed-plan` (plan 0194), is per PLAN rather than per pull
request: a `status: ready` plan on main whose newest `fleet.db` dispatch
is terminal with a non-`merged` outcome, has no live dispatch lease
(fleetlib's TTL/heartbeat verdict, never the lease's `state` field), and
has no open pull request a live steward still owns. It is named with
`fleet-requeue`, a `respawn` comment, or a status decision, depending on
whether a marked pull request exists and what state it is in — this tool
never runs any of the three itself.

**Exit codes.**
- `0`: clean scan, nothing stalled, nothing unreadable.
- `1`: at least one stalled pull request or failed plan found, no scan
  trouble.
- `2`: one or more scan troubles occurred (takes priority over reporting
  findings) — a bad configuration row, a token-helper failure (the whole
  scan is then skipped), a per-repository mode that is named but not yet
  built (refused explicitly rather than silently treated as the default
  mode), an unreadable/truncated read of pull requests, reviews, or
  commit statuses, or (for `failed-plan`) an unreadable `plans/` listing
  or an unreadable marked-pull-request dedupe scan. A `fleet.db` that is
  absent or lacks the `dispatch` view (eunomia plan 0036) is NOT a
  trouble — a normal state on a host whose pin has not advanced —
  `failed-plan` simply finds nothing there.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- A dedupe/state file recording pages already sent — per-head
  (repository, pull request, head commit) for the five pull-request
  states, so a new push re-pages and an unchanged head stays silent; per
  (repository, plan id, newest dispatch lease, UTC day) for `failed-plan`,
  so it re-pages at most once a day until the plan is settled — and scan
  troubles already paged once per reason per day. Written atomically; not
  written under `--dry-run`. A stored page entry only satisfies dedupe
  once `delivered` is true; an entry left `delivered: false` (the
  notification channel was down) is retried on the next run rather than
  treated as sent, for every state.
- One push notification per new finding and per new trouble, through a
  configurable channel if set, recorded either way to the fleet's shared
  page log.
- Reads from the forge (commit statuses, pull-request lists, review
  lists, and, for `failed-plan`, the plans tree on main and marked
  pull-request listings, through `bin/fleet-watch`'s own functions); no
  forge object created or modified. Reads `fleet.db` (`$FLEET_DB`, default
  `$EUNOMIA_FLEET_DIR/fleet.db`) read-only for `failed-plan`; never writes
  it. Reads dispatch-lease records on disk read-only, through fleetlib,
  for `failed-plan`'s liveness check; never claims, releases, or touches
  one.
- One subprocess: the configured token-helper command.
- Stdout: a scanning summary line, then one line per finding. Stderr: one
  line per trouble, and a refusal line for any repository configured to
  an unbuilt mode.

**Digest (plan 0283).** The per-item and per-trouble pages are `digest`
class: recorded in the page log, not pushed. After its scan, and not under
`--dry-run`, a run sends **one** push titled `fleet digest` (class `page`): the
count of this run's findings by state (`held` excluded), the count of
`digest`-class rows in the page log since the last delivered digest (or the
last 24 hours when none exists) by title, and a line naming `pages.jsonl` and
`stalled.log` for the detail. When both counts are zero nothing is sent. The
time of the last delivered digest is kept in the state file (`last_digest`); a
digest that is not delivered leaves it unmoved, so the next run retries it.
