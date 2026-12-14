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

**Plan 0275 (a branch on origin is never dispatched onto).** `_branch_on_origin` asks the forge for the branch by name (`get_branch`: 200 true, 404 false, anything else unknown), not for the plan file at a ref. In `_dispatch_one`, a plan with no marked PR whose `feat/<slug>` is on origin is not spawned: it is reported `plan-blocked` (form `branch`, dependency `feat/<slug>`, reason `branch-on-origin`) and paged once per episode (the page marker an earlier overlap or dependency block left is cleared when the recorded blocker changes to this one), the page naming the lease-less routes. An unreadable branch read skips the plan that cycle with a warning, no page. The entry clears only when the branch is gone; with an open marked PR the block is re-reported each cycle (no event, no page) so `blocked.json` keeps it. That replay's detail names the routes that work with a marked PR open and no lease (merge it, or close it, delete the branch and post `redispatch`, or `abandoned`). The overlap hold now runs after the marked-PR decisions, so a stuck plan is never reported as overlap, and the `_clear_blocked` calls run after every check that can report a block. The orphan sweep's redispatch asks `_review_path_allows` before starting, as respawn and resume do.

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

**Policy preview/reseat (plan 0247 D4/D5).** Once per cycle, gated on
`operator/eunomia` itself being a configured, enabled dispatch repository
(the same gate every other repo-scoped sweep in a cycle is held to):
- *Comment sweep.* For every OPEN pull request on `operator/eunomia` that
  changes `config/model-policy.json`, fetches that file at the pull
  request's head and runs `bin/fleet-models`' `preview()` against it,
  then posts one new comment (never edits a prior one) naming the seats
  that would move or be left with no model — a `Do not merge` first line
  only when one would be — never a block on the merge itself (only branch
  protection can do that, and making it a required status is a forge
  change outside this program's lease). Posts again only when the head or
  the rendered comment's own content changes (the latter alone, with the
  head unchanged, happens when the owner re-points a seat `fleet-models
  set` between cycles); never when the pull request does not touch the
  file at all; and names the defect, instead of a seat list, when the
  file at that head does not parse as a policy.
- *Reseat sweep.* Once the shipped `config/model-policy.json`'s own sha256
  differs from the one the last successful sweep finished acting on, moves
  every seat it now denies to the runner the comment sweep's own record
  for that exact content already announced for it (never to a different
  one, even if a live recomputation would now pick a different runner —
  that disagreement pages instead of moving anything) — through
  `fleet-models policy reseat`'s own `promised` cross-check, never by
  recording or trusting anything about a comment on its own. A seat with
  no default-tier runner left (`blocked`) is left as it is and paged once
  (`Seat has no model the policy allows`); same for a `mismatch`. Nothing
  here ever widens a seat, raises or lowers a tier, or touches a seat for
  any reason other than the policy now denying its stored runner — see
  `fleet-models`' own `reseat` for the full boundary.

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
- `blocked.json` in the fleet directory (plan 0211 D2), rewritten whole and
  atomically at the end of each cycle: the held and skipped repositories and
  every blocked plan, including the stuck forms of `plan-blocked` — `built`
  (a marked pull request merged and the plan still `ready`), `rejected` (it
  was closed unmerged) and `orphan` (a `path:` dependency nothing will
  produce) — each with its pull request. Read by other programs, never by
  this one.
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
  dedupe, the review path, the implementer seat and the human-merge gate)
  before acting on one, the same as it would on its own next cycle.
- The human-merge gate (plan 0268): a ready plan's newest commit on `main` is
  traced to its pull request, directly or through the merge commit that
  brought it in (found by a walk of `main` that runs until it has seen the
  commit, up to 60 pages). That merge is accepted only if it has two parents,
  the commit was not on `main` before it, the merged branch holds the commit,
  and its pull request has the merge as its merge commit, `main` as its base
  and the `merger` account as `merged_by` — all read from the forge in the same
  call. `plan_merge_proof` in `fleet.db` remembers the merge (or that none
  exists) so the walk is not repeated; it is a pointer and is never trusted
  without those four checks. A walk that stops short of the commit refuses
  without remembering anything. A merge made outside the forge is refused.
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
- An Auto implementer seat (plan 0264 D3): before every spawn (and
  redispatch), a read of the seat through `fleet-models`'
  `resolve_auto(launch=False)`. A member resolving lets the dispatch go
  on — the orchestrator's own `launch=True` call then records the pick and
  clears any hold row. A held read escalates to one `launch=True` call,
  which writes the `auto_hold` row and sends the page, only when that
  seat has no row of the seat's current tier yet, or that row's own
  `next_check` has passed — never on every cycle, so a 60-second cadence
  does not run the backoff up on its own. A held seat logs `plan-blocked`
  (dependency `auto-hold:implementer#1`, reason `auto-hold`) the same
  transition-only way every other blocked reason does, but never pages:
  the hold's own page (plan 0237 D3) is the page.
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
- Forge objects: one write, added by plan 0247 D4 — a pull-request comment,
  posted through `bin/orchestrator`'s `post_comment` (so it passes the same
  redaction every other comment this fleet posts does), on an OPEN pull
  request against `operator/eunomia` that changes `config/model-policy.json`,
  naming the seat changes merging it would make (see "Policy preview/reseat"
  above). Every other forge call remains a read (branch protection, plan
  file contents, pull-request list for dedupe, issue comments for a respawn
  request, a changed-pull-request's file list and head content). It reads
  pull-request and comment bodies but otherwise never writes them.
- Policy preview/reseat state files (plan 0247 D4/D5), under
  `<fleet dir>/policy-preview/`: `pr-<hash of "repo#number">.json` (`head`,
  and the sha256 of the comment body last POSTED for that pull request —
  the dedupe key: a cycle with neither changed posts nothing, including
  across a restart); `content/<sha256 of the candidate file's bytes>.json`
  (the `rows` `preview()` computed for that exact content — read back by
  the reseat sweep as the moves `config/model-policy.json`'s own matching
  content was last announced to make); `applied.json` (the sha256 of the
  shipped `config/model-policy.json` the reseat sweep last finished acting
  on — the gate that makes it a no-op once nothing has changed). Written
  only outside `--dry-run`, and only once every seat the cycle touched was
  handled, so a failed sweep is retried whole on the next cycle.
- Database (`fleet.db`): reads (never writes, directly) `repo_model` to
  compute "Policy preview/reseat" above; WRITES it too, but only through
  `bin/fleet-models`' own `set_runner` — this program never opens the table
  itself for a write — when the reseat sweep moves a seat the shipped
  policy now denies (actor `fleet-watch`, source `policy`; a
  `repo-model-changed` event exactly as any other `fleet-models` write
  appends one). Also reads (never writes) a settings table to resolve the dispatch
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

**Page classes (plan 0283).** Before it sends, the watcher's `notify` (and so `fleet-deps`, `fleet-merge` and `fleet-pin-advance`, which reach it) asks `config/pages.conf` (through `bin/pagepolicy.py`) for the page's class. A `page` is sent as before. A `digest` or `log` page is not sent: its row is still written to the shared page log, with `delivered: false`, the class as `detail`, and a `class` key, and the function returns true so no caller retries a page that was deliberately not sent. Every row the log receives carries `class`. An unclassified title is a `page`.

**Plan 0278 (meeting sweep).** The sweep's meeting job passes `--lane` for the
union of the lanes the sweep holds and every lane (met or not run) the findings
document for that head already records, each recorded one re-validated first
(`fleet-meet`'s lane check) so one stale lane cannot make the whole named set a
refusal. Only a read that establishes a recorded lane is gone (404/410) or no longer a
lane leaves it out; a read that does not answer defers the job to a later sweep, so a
re-meeting never replaces the document without a lane it had. A current findings
document ends the sweep's work for that plan. A signal-killed `fleet-meet` is exit 4.
`fleet-triage` exits 0 and 3 end the job and any other exit, a timeout or an OSError included, pages "refused", as
before plan 0278 (retrying a triage failure is plan 0298's). `fleet-meet` exit 4, a timeout or an
`OSError` is a failure: retried every `MEETING_RETRY_SECS` and paged as "failed"
once, after three in a row on one pair of heads; exit 1 pages "refused" and is not
retried. `meeting-triage` (written before `fleet-triage` starts) is not a lane
report phase, so a plan whose steward is triaging counts as live;
`meeting-triaged` ends it and `_last_phase` pairs the two. `meeting-failed` (the
third failure's page) is a report phase: a steward back to polling after it is
waiting, not spending.

The sweep's marker carries a token its job releases by (`--meeting-token`); each program runs in its own process group and a timeout ends the group. A sweep state without `what` (pre-0278) is met once more even at exit 1.
