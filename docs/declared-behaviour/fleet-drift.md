### bin/fleet-drift

declared

**Purpose.** A read-only watcher, meant to run on a schedule, that polls
each configured service's own health URL for its verdict on whether it is
running the default branch's code, and pages once when a service has stayed
behind (or unanswerable) for longer than its allowance. It never deploys,
restarts, or rolls back, and never computes a verdict of its own.

**Exit codes.**
- `0`: the run completed, whatever the services said.
- `2`: the configuration was refused (a malformed line, an unknown service
  name, or a duplicate) or the invocation was malformed.

**Writes.**
- One small state file (JSON) per watched service under the fleet state
  directory: when the current spell of non-current samples began, the latest
  state and its reason, and whether the spell has been paged.
- One page per spell once it outlasts the allowance, worded by the latest
  state, and one "current again" page when a paged spell ends; each page is
  recorded in the page log with this unit's name. A spell that was never
  paged ends silently.
- Page reasons come from a fixed vocabulary, never a response body or an
  exception message. `--dry-run` prints each classification and writes and
  pages nothing.
- Stdout: one line per run summarising the counts.

