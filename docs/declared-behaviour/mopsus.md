### bin/mopsus

declared

**Purpose.** Triage for a plan dispatch that failed: sweeps newly failed
leases, classifies each failure, and — mode permitting — issues a short
"handle" that, when given back to this program, opens an interactive
session pre-loaded with a brief describing the failure and candidate next
actions. Reads a per-repository mode from a config file (`escalate`,
`mechanical`, `triage`, or `off`); only `escalate` is built today.

**Exit codes.**
- `0`: a sweep with no unbuilt-mode refusals; `mopsus list` with or
  without recorded handles; `--format json` printed successfully for a
  known handle.
- `1`, grouped: a handle given on the command line resolves to no held
  brief (never issued, or since rotated away); `--format json` given a
  handle that resolves to no known failure.
- `2`, grouped: the mode-config file is unparseable, or names a mode
  outside the closed set for any repository or the default; a plain sweep
  (no handle given) found a newly failed lease under a mode that is named
  but not built — refused, though every `escalate`-mode failure in the
  same sweep is still paged before the refusal; argparse's own exit 2 on
  a bad invocation.
- Opening a handle with a brief replaces the mopsus process with a
  configured interactive program, handing it the brief text — the
  real-world exit code from that point on is whatever that program
  produces, not one mopsus itself chooses.

**Writes.**
- A lease-to-handle map plus a handle counter, rewritten atomically under
  a lock.
- One file per issued handle, holding its brief text, written once and
  never overwritten.
- Pages (one per newly failed lease, or a single summary page on a fleet
  area's first-ever sweep) through the same shared notification and
  page-log mechanism `bin/orchestrator` provides.
- Reads (never writes) the fleet's shared database, issuing only reads.
- Never touches the forge — the only forge-shaped output is two read-only
  links (a generic deep link and the direct pull-request link) shown to a
  human inside a brief when a failed lease left one.
- No event emitted; no database table written — a pure reader of tables
  `bin/fleet-collect` fills. *(Dated: this bullet describes `escalate` mode as
  first built. It predates the requeue and review-retry paths and does not
  describe them.)*
- In `mechanical` mode, for an interrupted dispatch that has an open marked
  pull request (ADR-0033, 2026-11-13): one `review-requeued` event with
  reason `interrupted`, then one `resume_request` row naming the failed lease,
  at most twice per repository, pull request and head and six times per pull
  request. For a usage limit that arrived after work began it first closes
  the stopped account's quota gate, as it does for a `quota` stop. It releases
  no lease on this path and reads the pull request from the forge.
  A review held behind a closed gate takes this path when the gate reopens,
  or when the orchestrator's hold check no longer holds the position the stop
  names because that seat was moved to another account (2026-11-17).

**Shape.** A brief: fixed fields (repository, plan id, lease, branch,
failure reason, process exit code, whether it timed out, elapsed time,
pull request if any, run-log and transcript paths), the tail of the run
log, and — once classified — a numbered list of candidate actions with
their cost. `mopsus list` stdout: one line per handle.

`UNDECIDED:` `mopsus list` is special-cased ahead of argument parsing, so
trailing tokens after `list` are silently ignored rather than rejected,
unlike every other subcommand.

