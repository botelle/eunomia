### bin/fleet-watch

declared

**Purpose.** The plan dispatcher: on each poll cycle, scans a configured
set of repositories on their default branch for feature plans ready to
build with no dispatch already in flight, confirms the default branch is
unforgeable by an automated account, and spawns one implementer process
per eligible plan up to a concurrency cap. Also reports drift in pinned
worktrees and surfaces dead dispatch processes. Deliberately mechanical:
it never edits a repository and never runs a model itself — everything
judgment-shaped is delegated to the implementer it spawns. Runs either
one cycle per invocation (the default, meant for a periodic scheduled
job) or as a resident loop (`--resident`) cycling on a configurable
interval.

**Exit codes.**

One-shot invocation:
- `0` — normal completion in every case: a full cycle whether or not
  anything was dispatched, `--dry-run`, `--pins-only`, and every
  early-return refusal inside a cycle (a missing or unusable implementer
  entry point, an unreachable protection check, no forge token, an empty
  repository list) — all reported to stderr and/or a push notification,
  never by a nonzero exit. `UNDECIDED:` whether "this cycle could not
  scan" should ever be distinguishable by exit code from "this cycle
  scanned and dispatched nothing" — today it never is. A second
  concurrent instance, detected via a lock file, also exits 0 after a
  warning, by design (one watcher, one cap, no second scheduler).
- `1` — configuration validation failures (an unrecognised verdict
  source, a malformed request timeout, a malformed page-margin setting,
  an unrecognised spawn mechanism, a cycle interval outside its allowed
  range), each read live rather than once at startup, so this can happen
  at any point in a cycle; and, in `--resident` mode only, an inability to
  acquire its own singleton service lease at startup.
- `2` — argparse's own exit on an unrecognised flag or bad usage.
- `UNDECIDED:` in one-shot mode, an exception raised inside a cycle is
  **not** caught — it propagates as an uncaught exception (exit 1, full
  stack trace on stderr). This is inconsistent with `--resident` mode,
  where the equivalent exception is deliberately caught and logged so the
  scheduler survives; nobody appears to have decided whether a one-shot
  run crashing loudly on a bad cycle is intended or incidental.

Resident mode does not normally exit: it loops until a termination signal
(finishes the in-flight cycle, releases its service lease, exits 0 — never
mid-cycle, so it never drops an in-flight dispatch as an orphan) or until
it detects its own code has moved to a new, non-diverging commit and
nothing it spawned is still running, at which point it deliberately stops
so an external supervisor relaunches it on the new code (also exit 0). A
cycle-body exception in this mode is caught, logged, and the loop
continues.

**Writes.**
- Lease records for each dispatched plan and for its own resident-mode
  singleton lease, created and released by shelling out to the lease
  tools described above — this program decides when and what, the lease
  tools own the record shape. This includes releasing an orphaned dispatch
  lease (implementation or test-lane) once its plan reads `done` or
  `abandoned` on `main` (plan 0179 D2, ADR-0029) — through
  `fleet-release --force --expect-orphaned`, recording `plan-done` or
  `plan-abandoned` as the release's reason. A lease of a plan still `ready`
  is never released here, whatever its pull requests say.
- One-shot notification markers: empty marker files, created once per
  distinct condition (a real lease id, or a synthetic key for a condition
  like a rejected token, an unreachable broker, or a blocked plan),
  deleted on recovery so the same condition can page again later. A
  periodic sweep also deletes any marker whose apparent lease is no
  longer live.
- Blocked-plan state files: one short line of plain text recording the
  unmet dependency and reason, used only to gate re-emitting the
  `plan-blocked` event on a transition, deleted when the plan is no
  longer blocked.
- Pin-drift state files: one JSON object per watched pin, recording its
  state, head commit, first-seen time, and whether it has been paged.
  Written only on a state transition, never under `--dry-run`.
- A session liveness file (resident mode only), touched once per cycle.
- Its own process lock file — a pure mutex, holds no data.
- Resident mode only (plan 0187): between cycles, rotates its own
  `watch.log` (the file `StandardOutPath`/`StandardErrorPath` both name)
  once it is about seven days old, to a dated, gzipped weekly archive under
  `logs/archive/` beside it — `logs/archive/watch-<start>-<end>.log.gz`,
  both dates UTC and inclusive, `-2`/`-3`/... appended on a name collision.
  Every archive is kept; nothing here prunes one. Publication is atomic: a
  `.`-prefixed, non-`watch-*.log.gz`-matching partial name is fsynced and
  checked with `gzip -t` before the final rename, and the uncompressed
  intermediate is deleted only after that rename succeeds, so a crash mid-
  gzip leaves either the intermediate or a recoverable partial, never a
  truncated archive. Reopens its own stdout/stderr onto a fresh file at the
  active path immediately after the rename, so the inherited descriptor
  launchd handed it at start never keeps writing into the now-archived
  inode. A `.partial` left by an interrupted rotation is cleaned up and its
  gzip redone on the next attempt, independent of whether a new rotation is
  due that cycle.
- Reads, and (outside `--dry-run`) deletes, the wake spool `bin/fleet-depsd`
  writes (plan 0181): one small JSON file per `(repo, plan)` whose last
  dependency hold just cleared, named by a content hash so a burst of writes
  coalesces. A matching file is removed before its plan is dispatched
  (consume-once); under `--dry-run` nothing is removed, matching every other
  mutation this program skips in that mode — a dry run must not spend the
  one real wake an armed rerun needs. A file this program cannot parse is
  removed with a warning (even under `--dry-run`, since it will never parse
  differently) rather than left to jam every later pass. A wake is a hint,
  never an instruction — this program re-checks every gate (the quota hold,
  the cap, the protection verdict, main's own health, dependencies, overlap,
  dedupe, the review path and the human-merge gate) before acting on one,
  the same as it would on its own next cycle.
- Events (appended to the fleet's shared event ledger): `plan-dispatched`
  on every successful spawn (detail: plan id, session, branch, lease,
  spawn mechanism); `plan-failed` with a reason of "lease assign failed"
  or "spawn failed"; `plan-blocked`, emitted only on a transition in the
  blocking reason, never once per cycle (detail: plan id, the unmet
  dependency, its form, and the reason — plan 0180 adds `unattested`,
  `not a slug` and `store unreadable` for an `external:<slug>` entry, and
  `unmet`/`dangling`/`abandoned`/`unreadable` under form `plan` for a
  `plan:<owner/repo>:<id>` entry); `pin-drift`, with the pin's path,
  ref, head, target, and its state transition.
- A push-notification attempt log: one row per attempt, delivered or not,
  appended to the fleet's shared page log, whether delivery succeeds,
  fails, or (when no push channel is configured) degrades to a single
  stderr line — which is still treated as delivered, so an unconfigured
  watcher does not repeat the same page every cycle forever. `UNDECIDED:`
  this means a deployment that never configures a push channel gets every
  page exactly once, ever, with no way to rediscover it short of clearing
  the marker file by hand. Alongside the existing "Main is red"/"Main is
  green"/"Main health unreadable" pages, plan 0227 D5 adds "Main tests not
  finished": once, not repeated, when a repository's main-health state has
  read `running` at one unchanged tip, or (only for a repository with its
  own `main_tests_contexts`) `none` at one unchanged tip, for more than the
  same six hours the "Main health unreadable" page already waits; a tip
  that moves, or a state that changes, restarts that clock.
- Stdout: one line per dispatch, per dry-run decision, per concurrency-cap
  change, per reaped stale job record, and a per-cycle summary. Stderr:
  every degraded/refused/blocked/undetermined condition, one line per
  occurrence.
- Forge objects: none created or modified — every forge call this program
  makes is a read (branch protection, plan file contents, pull-request
  list for dedupe, issue comments for a respawn request). It reads
  pull-request and comment bodies but never writes them.
- Database: reads (never writes) a settings table to resolve the dispatch
  concurrency cap, opened read-only, falling back to a configured default
  if unset. Also reads (never writes, never caches) `dependency_attestation`
  for each unmet `external:<slug>` entry, opened read-only (plan 0180); a
  missing database or table reads as unmet, never met. Also reads (never
  writes), per repository, a `main_tests_contexts` row (plan 0227 D1/D2):
  one or more `|`-separated commit-status context prefixes that replace —
  never join — the fleet-wide `main_tests_context_prefix` for that one
  repository, when it has one. A read that fails (the database itself
  unreadable, as opposed to simply absent) falls back to the prefixes the
  repository's own main-health state file last recorded, or the
  fleet-wide prefix when it has none recorded either — never silently
  resuming the fleet-wide prefix for a repository whose record names
  others — and is warned on stderr once per cycle across every repository
  the failure touches, never once per repository; a database that simply
  does not exist yet warns nothing.
- Main-health state files, one JSON object per watched repository (plan
  0144 D4, plan 0227 D1–D5): the tip and commit decided, its state
  (`green`/`red`/`running`/`none`/`unknown`), the failing contexts, the
  oldest commit of the current red run, the prefixes and whether they are
  the repository's own (plan 0227), and the bookkeeping behind each page —
  `completed`/`pending_page`, `unknown_since`/`unknown_paged`, and, new in
  plan 0227, `running_since`/`running_paged` and `none_since`/`none_paged`
  for a state that never settles at one tip. Plan 0230 adds `tip_seen_at`
  (when this tip was first recorded) and `provisional`: a `green` or `red`
  whose decided commit is an ancestor of the tip, not the tip itself, is
  `provisional` while the tip is younger than five minutes, and a
  provisional record is walked again on the next read even though the tip
  is unchanged — in place of the no-walk shortcut a settled `green`/`none`
  gets, and, for `red`, in place of the single status read of its red
  commit. Every other result (one decided at the tip itself, `running`,
  `none`, `unknown`) is `provisional: false`.
- Subprocesses it runs: a token-helper command to mint a forge API token
  (its output is never logged); read-only git commands for worktree/pin
  inspection (never a push, checkout, or reset); a process-table read
  before a self-restart; the lease-grant and lease-release tools
  described above; a readiness probe against its implementer entry point
  before arming any dispatch; and the actual dispatch itself, launched
  either as a detached background process or registered as a supervised
  job with the host's own process supervisor — not a bare background
  process, because an orphaned one cannot open outbound network
  connections on this platform.

**What it explicitly does not do:** move or re-point a pin, act on
staleness itself, run a model, or write anything to the repositories it
scans.

