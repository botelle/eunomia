### bin/orchestrator

declared

**Purpose.** A deterministic wrapper that carries one feature plan through
its whole dispatch lifecycle: workspace setup, building a prompt from the
plan file, spawning an implementer session, verifying a marked pull
request exists, running a bounded review-and-fix loop, then stewarding the
approved pull request — taking instructions from its owner through
comments and enforcing a post-approval freeze — until it reaches a
terminal state, then releasing the lease. Invoked by the watcher with a
repository, a plan path, and a lease id, or with a single readiness-probe
flag the watcher polls before it will arm at all.

**Plan 0275 (credential stops carry a phase).** Every `implementer credential rejected…` stop that reaches `plan-failed` ends with ` — before any work` or ` — after work began` after the unchanged `rejected_prefix()` output: the first-run stops compute it with `work_began()`, the fix-round stop, and a `claude_token()` stop wrapped by a merge-main, fix-round or follow-up session, always say `after work began`. A reason with no phase counts as `after work began`.

**Exit codes.**
- `0`: the readiness probe when nothing is left unbuilt; the only success
  outcome of a real dispatch — the review loop reached approval, the pull
  request later reached a terminal forge state, and the lease was
  released.
- `1` — every one of these funnels through one handler that writes a
  `plan-failed` event, pages a human best-effort, and warns to stderr,
  covering: workspace setup failing after several retries; the plan file
  unreadable from the checked-out worktree; the plan's raw text matching
  a credential-shaped pattern (refuses to build a prompt from it at all);
  routing unresolved (an unrecognised initiator, no runner configured for
  this repository or a fleet default, a named runner that doesn't exist,
  a credential-kind mismatch, a plan zone routed to the wrong class of
  runner, a missing or wrong-shaped lease, an unreadable prompt preamble,
  a missing or invalid wall-clock bound, the routed runner carrying a
  model-policy `read` or whole-repository deny for this repository —
  checked whatever paths the plan declares, plan 0203 — or, on a `critical`
  repository only, a `change` deny whose denied paths the plan's own
  declared `paths:` overlap); branch/session setup refused
  (harness not available; a runner declared but not actually wired up;
  the branch already existing on the remote; a local-only branch that
  won't clean-delete); an unexpected exception while spawning or running
  the implementer session; verification of a marked pull request unable
  to even start (token-helper failure, a malformed timeout setting); an
  unexpected exception during verification; the implementer session
  hitting its wall-clock bound (terminated; a marked pull request found
  afterward is explicitly not accepted as a late success); no verified
  marked pull request found once the session finished (covering: the
  pull-request list unreadable after retries; no pull request with this
  lease's branch; wrong author; wrong base branch; the required marker
  line missing and this program's own attempt to add it failing; the
  plan's status at the pull request's head not `done`); the review loop
  unable to start, or raising unexpectedly; the review loop finishing
  without approval (bound exhausted, or any single round failing for an
  unreadable head, CI never resolving or becoming unreadable, the
  external review dispatcher failing or timing out, reviews unreadable, a
  reviewer exiting cleanly but posting no review at the reviewed commit, a
  non-approving verdict carrying no readable blocking finding, a fix
  session refused/erroring/timing out, or a fix session pushing no new
  commits); and — the one case that returns `1` directly rather than
  through the shared handler — the steward unable to release the lease
  after the pull request reached a terminal state, which pages but does
  **not** emit a `plan-failed` event, since it is treated as an operator
  problem rather than a failed plan. Every exit above, once the lease
  activated, passes afterward through a last settling step (plan 0179 D1,
  ADR-0029): when the lease record is this run's (its `holder` is this
  `EUNOMIA_SESSION`) it reads the plan file on `main`; for any other lease
  (unreadable or missing record, no session, another holder) it makes no forge
  call, runs no token helper, logs `lease-settled released=0 held=unread` and
  holds (plan 0277). Otherwise it reads the plan file on `main` and, when that reads `done` or
  `abandoned`, releases the lease there too — recording the fact as the
  release's reason — rather than leaving it held. A lease that would not
  release at that point pages (but, like the steward's own case, emits no
  `plan-failed`) and the run's own exit code is unchanged either way.
- `2`: wrong number of positional arguments, or no session identity set
  (both warn-only, logged/emitted/paged); the lease failing to activate
  (this one does log, emit, and page).
- `UNDECIDED:` two failure sites — a malformed lease id caught at the very
  start of the run, and an invalid evidence-path check re-raised rather
  than handled — are not routed through the shared failure handler at
  all, and escape as an uncaught exception (exit 1 in practice, but
  without a logged/emitted/paged failure). This contradicts this file's
  own stated invariant that every refusal goes through exactly one place.
- `UNDECIDED:` a fully successful run never emits any event from this
  file — the only event type this file ever emits is `plan-failed`.
  There is no positive counterpart, so nothing in the event stream
  signals a plan's success from this program.
- `UNDECIDED:` the readiness probe only inspects its first argument, so
  extra trailing arguments are silently accepted rather than rejected.

**Writes.**
- A structured, per-lease run log (path shape keyed by lease id), opened
  in append mode before the lease is even activated: one line per fact,
  timestamped and phase-tagged, passed through a redaction pattern set
  before being written. Its own open failure is swallowed, never fatal.
- An ssh handshake trace file, same path with a different suffix, written
  only from the second workspace-setup retry onward — verified by its own
  author to carry no private key material, password, or token.
- A session transcript per spawned session (directory kept deliberately
  outside the fleet's own ledger tree; refuses a configured directory
  that resolves inside it), one file per session, written once and never
  appended to, holding the session's whole merged output, redacted as one
  block using a wider rule set than the log/comment redactor —
  deliberately, so a credential split across two read chunks is still
  caught.
- An append-only page-attempt log, shared fleet-wide, one row per
  notification attempt whether or not delivered.
- The worktree's own local git identity configuration (best-effort; a
  malformed value just leaves it untouched).
- Forge objects: never creates a pull request, issue, or label, and never
  posts an approving or any other review — asserted by this program's own
  design and covered by a test asserting zero approval calls; all pull
  request creation is left to the spawned session. The final lease-settling
  step (plan 0179 D1) reads the plan file's contents at `main`, and nothing
  else — never a pull request — to decide whether to release. It edits an existing
  pull request's body exactly once, appending (never replacing) a plan
  marker line, only after independently verifying the pull request is
  this run's own. It posts several fixed shapes of issue-thread comment:
  a machine-readable review-round ledger after every review loop; a
  deferred-findings comment after an approval; acknowledgement comments
  for owner instructions, freeze-exception grants, and any other comment
  it observed but did not act on (quoted back, explicitly marked
  not-acted-on); and assorted plain-text status comments (follow-up
  routed/opened/failed, session-timeout notices, a frozen-branch-moved
  alert, a re-review outcome, a worktree-checkout failure). All comments
  are redacted before posting. When routing allowed the plan despite a
  `change` deny that still binds the routed runner on this repository (only
  reachable on a `critical` repository whose declared `paths:` avoided the
  denied group, plan 0203), a plain-text comment naming the runner, the
  rule and the denied globs is posted once the marked pull request exists —
  best-effort, like the ledger and deferred-findings comments.
- A spec-regression-gate checklist comment (plan 0191), posted whenever its
  computed state differs from the state of the newest such comment already
  on this exact implementation head (so a state that recurs at a head is
  reposted, not silently skipped), on an implementation pull request whose
  plan's own `paths` lease reaches a `spec_watch` rule from the target
  repo's `governance.yaml` — a plan reaching none gets no comment at all.
  `passing` is `fleet-meet`'s own `all_passed`, never re-derived from
  per-test outcomes alone: a refused or timed-out lane, a dispatched lane
  never read, and an empty suite are all evidence against a pass, even
  though none of them is itself a non-passing test. It opens with
  `<!-- eunomia:spec-regression-gate plan=<id> head=<sha12> state=<state> -->`
  and `state` is exactly one of `missing`, `stale`, `failing`, `passing` or
  `waived`; see `docs/spec-regression-flow.md`. It carries the sha256 of
  every spec document the pull request's own diff touched, the mediator's
  identity when `fleet-triage` has already run, and, when waived, the
  waiving owner's login and reason. It is never a commit status and never a
  review, it asserts the same way `fleet-triage`'s own comment does that it
  carries no `Ack:` line, no `Plan:` line, and no second `eunomia:` marker,
  and it never spawns `fleet-meet`, `fleet-triage` or an implementer
  session — it only reads their already-written `findings.json` and
  `triage.json`, and the thread, for an owner-authored two-line
  `Spec-gate-waive: <reason>` / `Head: <sha>` exception scoped to the exact
  head.
- The steward's acks (plan 0272): a comment consumes an id only when its body
  begins with the `ack()` header, the ack marker on line one and `Ack: #<id>`
  alone on line two; an `Ack:` line later in a body consumes nothing. A bare
  `unfreeze`, with or without Minos's signature line, is acked as a grant and
  never run. A frozen-branch ack carries the owner's whole instruction in the
  fenced `unfreeze` block, unless it matches a `fleet-leak-watch` `FINDINGS` or
  `PARANOID_FINDINGS` shape, in which case the text is withheld and the shapes
  are named.
- Event `plan-failed`, `detail` carrying the plan id, lease id,
  reason, and optionally a log/transcript reference, pull request number,
  or round count. Only the one stop that finishes with no verified marked
  pull request (and only when a session actually ran this invocation, which
  a `--resume` run never does) also carries `said` (plan 0253): the session's
  own final message, redacted with the wider transcript rule set, collapsed
  to one line and cut to 300 characters. `said` is absent — not empty —
  when there is no session, the final message is empty, or the result
  reader found no final-message record and fell back to the whole
  transcript (a session killed before it wrote one): nothing distinguishes
  a sentence from the raw transcript in that case, so none is quoted.
  `reason` itself never carries any of this text; mopsus classifies `reason`
  by pattern, and free text from a session could match a class nobody asked
  for. A failed emit is swallowed, never blocking the exit
  path it is attached to. Also event `plan-question` (plan 0161), once an
  implementer session stops on a structured question instead of guessing:
  `detail` carries the plan id, question id, `section`, `question`,
  `why`, `options` (`[]` when the implementer offered none), `blocking`,
  and `where` (the pull request or issue the question was posted on). The
  text fields are the implementer's strings after redaction, not verbatim
  (plan 0271): a question carrying a high-signal secret shape stops the plan
  with `plan-question carried a secret`; one carrying only a noisy shape such
  as a 40-hex commit id is posted with `[redacted:long-hex]` in its place.
- Database: writes none of the fleet's own tables directly; the lease
  record itself is only touched by spawning the separate lease-activation
  and lease-release tools.
- Subprocesses: the implementer/fix/instruction session harness itself,
  given the whole prompt on standard input only, never on the command
  line, run in its own process group so a timeout can be swept including
  any grandchild, and killed by an escalating signal on both timeout and
  normal exit; a background sampler tracking that process group's peak
  memory, recorded only into the run log; the lease-activation and
  lease-release tools, re-invoked as separate processes; read-only git
  plumbing in the worktree (never a push — pushing is left to the spawned
  session's own credentials); a token-helper subprocess for the one
  "authoring" credential this whole program uses for every forge call; an
  optional push-notification subprocess and HTTP call, best-effort,
  recorded to the page log regardless of outcome; and an external review
  dispatcher command, given the full parent environment (unlike the
  tightly restricted session child) plus one added variable naming a
  reviewer-mandate file — this subprocess is the one that actually holds
  the reviewing credential and posts the review; this program never sees
  that credential and never reads a verdict from the subprocess's own
  output, only from the forge afterward.

**Shape.** Stdout: none, ever — every diagnostic goes to stderr, and in
normal operation the watcher discards this program's stderr, so the run
log and the page record are the only channels that survive. Pages use a
handful of fixed titles covering the failure classes above. The one stop
described above that carries `said` also quotes it in the page body, as
` Session said: "<said>"`, after the reason and before the log/transcript
pointer; every other stop's page is unchanged. Run-log lines
are single-line space-joined facts, never multi-line structured data — a
deliberate distinction from the transcript, which is the session's raw,
unsummarised output. Every pull-request comment this program writes is
markdown; the two "ledger" comment types carry a machine-readable anchor
so a later run can parse its own prior state back out of the thread
rather than relying on any local file.

**`RUNNERS`, at import (plan 0262).** Seven Claude seats (`sub-sonnet`,
`sub-opus`, `sub-fable`, `sub-opus-5-5`, `sub-sonnet-5`, `api-sonnet`,
`sub-haiku`) declare a `follows` field naming the Claude family
(`fable`/`opus`/`sonnet`/`haiku`) their `model` is kept in step with.
Resolved once, when this module is imported, from `bin/fleet-families`'
`model_for` — never per dispatch, so a run never starts one version and
reports another. A missing, locked or malformed `fleet.db` gives every
follower its own literal SEED instead, never an exception: this module is
imported by fleet-watch, mopsus, fleet-models and most of the test suite,
so the import itself must never fail or block on that database. Every
other runner declares `follows=""` and is never touched by this.

**An Auto implementer seat (plan 0264 D2).** `resolved_implementer_env`
resolves an `auto-<tier>` stored value through `fleet-models`'
`resolve_auto(launch=True)` before the dispatch's first phase, filling
`EUNOMIA_IMPL_RUNNER` with the concrete runner it picked — the raw
`auto-…` value never reaches `route_implementer`. `resolve_phase_runner`
does the same before every later phase in the same lease (a fix round, a
follow-up, a merge-main retry, an owner instruction): an `EUNOMIA_IMPL_RUNNER`
override or a seat still holding a concrete runner returns `route`/`cred`
unchanged, and only an `auto-…` seat with no override is re-resolved, since
a long-running lease can cross a subscription reset. A re-resolution is
never placed directly as `RUNNERS[name]` — the new name is run back
through `route_implementer` itself, so a later phase's pick gets exactly
the first phase's checks: the zone allowlist (ADR-0006 §7), the credential
it needs, `check_open_weights_box`, and the policy/path-deny gate (plan
0203 D1), never a bypass that could send a private-zone plan's text to a
cloud runner mid-lease. A hold reached either way (`fleet-watch`'s own
pre-dispatch check already resolves the seat before this process is ever
spawned, so this is the race that check closes, not the common case)
blocks and polls at `steward_poll_secs()`, holding the lease, until a
fresh reading qualifies — never on a timer. `seat_spend`'s implementer
branch and its reviewer-position loop, `review_quota_hold` and
`_cihost_review_seat` all resolve a
stored `auto-…` value through `resolve_auto`'s read mode before judging it
— a held slot spends no account and is read as unresolved, never
`SEAT_UNKNOWN`. `expected_reviewers` and `_lane_review_seat` are unchanged:
neither reads a seat's runner name at all.

**Page classes (plan 0283).** Before it sends, `notify` asks `config/pages.conf` (through `bin/pagepolicy.py`) for the page's class. A `page` is sent as before. A `digest` or `log` page is not sent: its row is still written to the shared page log, with `delivered: false`, the class as `detail`, and a `class` key, and the function returns true so no caller retries a page that was deliberately not sent. Every row the log receives carries `class`. An unclassified title is a `page`. `page_class` and `hold_back` are the two helpers the other senders reuse; `record_page` adds the `class` key to every row it writes.

**Plan 0278.** The deferred-findings comment is the union, de-duplicated by
finding text, of the MEDIUM and LOW findings of every review at the approved
head, not only the newest. Fix-round and CI-fix prompts carry every plan hint
(ADR-0032 §2); `plan_pull_requests` also returns a closed, unmerged pull request a
returned one names as `re-land of #N` when #N changed the same plan file, up to
three steps back (the title's last mention first, since `bin/fleet-rebase` appends
one per re-land; else the body's). `_lane_review_seat` falls back from `lane_reviewer` to
`code_reviewer` exactly where operator/talos `dispatch-review.py` does (commit
7a37598); `expected_reviewers` refuses a second reviewer at ordinal 3 or higher
(reading the position from the reviews' provenance trailers is plan 0298's). The steward
runs `fleet-meet` and `fleet-triage` as child processes in their own process
group, polled each cycle (one at a time, `MEET_TIMEOUT` each), so owner
instructions are read at the usual interval; the children's group is killed when
the steward ends or is terminated. Exit 1 of `fleet-meet` pages "refused" once; exit
4, a timeout or an `OSError` is retried after `MEET_RETRY_SECS` and pages "failed"
once per head after three in a row. `fleet-triage` exits 0 and 3 end the step;
any other exit is a refusal, paged once, as before plan 0278 (retrying a triage
failure is plan 0298's). `meeting-triage` is written before `fleet-triage`
starts and `meeting-triaged` when it ends. `findings_current` also returns false
when a `not_run` lane has a new head or a human approval at its head, or when
the caller passes a lane in neither `lanes` nor `not_run`.
