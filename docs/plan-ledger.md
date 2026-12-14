# A plan and what became of it

*Companion to `docs/plan-triage.md` (why a plan's status is a claim, not proof),
`docs/plan-graph.md` (the same front matter, drawn) and `docs/fleet-db.md` (the
`dispatch` view this reads). Implements plan 0061.*

`fleet-plan ledger` puts each plan next to the dispatches that ran it: how many
runs, how the latest one ended, which pull request it produced, how many review
rounds it took, and how long the implementer sessions ran. It is **provenance,
not a verdict.** Whether a plan's work exists is `fleet-plan audit`'s question,
answered from the work; this answers *who ran it and what merged*.

```
fleet-plan ledger [paths...] [--format table|json] [--db FILE] [--repo owner/name] [--verdict] [--cost]
```

With no paths it reads every plan under `plans/`. It writes nothing — not a
plan, not the database, not a marker file — and it exits 0 whatever it finds,
because a finding about a plan is not a failure of the command.

## Why it exists

A plan's `status` is a claim someone typed; a dispatch row is a thing that
happened, and nothing put them side by side. `fleet-plan list` reads only the
files, the `dispatch` view reads only the runs, and `fleet-plan audit` asks
whether a plan *can* dispatch. On 2026-09-17 `0057` failed at 12:16Z with
*"round 1: fix session timed out after 90 min"* while its plan file read
`ready` — indistinguishable from a plan nobody had merged — and it was found by
a hand-built join, not by any tool.

## Columns

| column | meaning |
|---|---|
| `id`, `status` | the plan file's own front matter |
| `runs` | dispatches recorded for this plan **in this repo**; `-` when there is no dispatch data |
| `outcome` | how the newest run ended: `merged`, `closed`, `failed`, `not-terminal`, `none` (no run), `unknown` (no dispatch data) |
| `pr` | the newest run's pull request number |
| `pr_state`, `pr_source`, `pr_as_of` | that pull request's state, **where it came from**, and when — see below |
| `rounds` | review rounds, summed across every run |
| `impl_seconds` | implementer session seconds, summed across every run and every fix-round exit (`dispatch.seconds` alone is only the *last* exit, which is why it is not used) |
| `class` | `claimed`, `stalled`, or `-` |
| `reason` | for a failure, the run's own `failure_reason` |

## `repaired_by` (plan 0089)

Not a table column — printed as a count and its classes beneath a plan's row,
the way the cost block is — but present on every row in `--format json`:
`repaired_by: [{"id", "class"}]`, one entry per OTHER plan in this same repo
whose own `repairs` front matter names this plan, empty when none does. It is
derived purely from reading every plan's front matter; nothing here writes it
back to the repaired plan's file. `counts.repaired` is the number of rows
with a non-empty `repaired_by`. See `docs/feature-plans.md` for the field
itself and its closed class set, and `docs/plan-graph.md` for the same data
drawn as a graph.

`not-terminal` is deliberate wording: a lease with no terminal record may be
running, or may have died without writing one (`docs/fleet-db.md`, the terminal
phase rule). The ledger does not call it running.

## What it cost (plan 0076)

Under a plan's summary row, when `--cost` is given or the plan has any linked
session, an indented block: one line per dispatch, one per review round of that
dispatch's pull request, then a `total`.

```
0068-the-dispatch-cap | ready | 1 | merged | 68 | ...
    branch--feat-0068-…--002  2026-09-22T01:53:00Z  merged  processed 46.7M  output 118k  turns 204  minutes 34.8  sessions 1
      round 1  REQUEST_CHANGES  processed 650k  output 21k  minutes 5.0
      round 2  APPROVED  processed —  output —  minutes —
    total  processed 47.4M  output 139k  partial
```

* **`processed`** is every input token the session read — fresh, cache read and
  cache write; **`output`** is what it wrote. Say which; never call output
  "used". The unit is tokens, **never dollars**: everything here runs on a
  subscription, and the CLI's `total_cost_usd` is an API-equivalent the fleet
  does not pay.
* A dispatch line sums **over that lease's linked implementer sessions** (the run
  and each fix round), with the session count. If any of the lease's pairs could
  not be linked it carries **`partial`** after the numbers — a partial sum is
  printed only when labelled. A run or round with no linked session prints `—`
  in each cost column, not 0.
* `total` sums the runs and rounds that linked, and carries `partial` if any
  dispatch line does **or any round is unlinked**.
* The link is deterministic: a run to its session through the worktree path and
  the run's time window, a review through the `session=` field of its provenance
  line, each **unique or absent** (`docs/fleet-db.md`, `dispatch_session`). The
  153 reviews before that field existed show `—`; they are not backfilled by
  window.
* `--format json` adds, per plan: `dispatches: [{lease, started, outcome, pr,
  sessions, unlinked, cost}]`, `review_rounds: [{pr, round, verdict, cost}]` and
  `total: {processed, output, partial}`, with raw integers (`cost` is `null` when
  nothing linked). The rounds list is `review_rounds`, not `rounds`, because
  `rounds` is already the summary column's count.
* When `fleet.db` predates the two views, or has no `review` table, the summary
  prints unchanged and `--cost` says `cost: unavailable`.

**How to read it: processed grows with turns × context, so a run past ~60 turns
is a plan asking too much of one session.** The measurement: 0067 at 32 turns
processed 2.2M, 0019 at 64 turns 9.8M, 0068 at 222 turns 46.7M. Two turn counts
exist and they differ: `num_turns` on the CLI's result line (222 for 0068) counts
every API round-trip including tool loops, while the `session` table's `turns`
column counts distinct assistant messages (204 for the same run). The block
prints the table's; the rule of thumb above is the CLI's.

## Two classes, and how to read them

Both are pointers at a place to look. **Neither says the plan is unfinished.**

| class | meaning |
|---|---|
| `claimed` | `status: done` and **no dispatch record**. A person decided it; the fleet has no run to show. |
| `stalled` | a failed dispatch and no successful one, whatever the file says. |

**`claimed` is not an accusation.** `status: done` answers *"did someone decide
this was finished"*, and it is routinely read as *"did the fleet build it"*.
Most of the twelve predate the dispatcher and were done by hand because there
was nothing to dispatch them — several of them **are** the dispatcher
(`0004-plan-dispatcher`, `0010-implementer-session`, `0011-review-loop`). The
report prints that sentence itself, in both formats, so the column is not read as
a list of lies.

**A `stalled` row is not an unreviewed pull request.** `0057` is both: its
dispatch failed, and its pull request #443 sat green with no review. This tool
reports the first and only *names* the pull request; the second is
`fleet-stalled`'s (plan 0060). Two tools describing one condition in different
words is how an operator learns to read neither.

A plan with a failed run and a later successful one is **not** `stalled` —
`0045` failed on 2026-09-12 and merged as #479 on 2026-09-21.

## The join

**A dispatch belongs to a plan by the plan id the run recorded, exactly — and
to the plan's own repository.** Never by branch name: branch names are
truncated (`feat/0057-the-verb-inventory-covers-fleet-orp`), so a match on them
is a prefix guess that collides the first time two plans share one. Under
`--verdict` the pull request is resolved through the `Plan:` marker, line-anchored,
via `fleet-watch`'s `marked_pr` — `0009-auth`'s lookup cannot land on
`0009-auth-v2`'s pull request.

**Scoped to one repository, and it says which.** The dispatch table carries
every repository's plan ids — on 2026-09-21, 30 of its 58 distinct ids belong to
somebody else. Listing those as plans missing from this repo's pin would be wrong
in the most confusing direction, so the scope is `--repo` or the checkout's
`origin`, and the header names it. If neither can be determined the command
refuses (exit 2) rather than guess. A dispatch of *this* repo whose plan has no
file here (renamed, removed) is named under `unmatched`, not dropped.

**`approved` is read from the plan files' own checkout (plan 0224 D1), not
this process's own directory.** Given plan paths, `ledger` finds their git
checkout with `git rev-parse --show-toplevel` on the first file and reads
`origin/main`'s history there; plan files from two different checkouts are
refused outright (exit 2, no rows), named by both their roots. When that
checkout cannot be used — the files are not in a checkout at all,
`origin/main` does not resolve in it, or it is a shallow clone — `approved`
(and `submitted`, when it would have named a pull request from the landing
commit) reads `state: "unknown"` with that reason, rather than falling back
to `REPO_ROOT`, the process's current directory, or `HEAD`: a shared
checkout sits on whatever branch its last session left, and every
repository but this one's own used to read eunomia's own history this way
(367 of 567 plans, measured on opshost, 2026-11-15).

## A missing database is not a finding

`fleet.db` is derived, can be mid-rebuild, and `fleet-plan` runs on hosts that
never ran `fleet-collect`. It is opened `mode=ro`. If it is absent, unreadable,
or has no `dispatch` view, **every plan reports `unknown`, no plan is `claimed`,
and the command exits 0** — the absence of a record is not evidence that nothing
ran. `unknown` is a different thing from `none`: `none` means the database was
read and this plan has no run in it.

## `fleet.db` is an index, not an authority

`dispatch.pr` and the outcome beside it are frozen when the event was written;
`fleet-collect` never polls the forge (`docs/fleet-db.md`). So a pull request's
state is one of two things and is always labelled which:

| `pr_source` | meaning |
|---|---|
| `fleet.db` | as the record last saw it, **as of `pr_as_of`**. Not fresh. A pull request closed since still reads `merged` here. |
| `forge` | read just now, under `--verdict` |

## `--verdict`

Opt-in, because it costs forge reads. It does two things:

1. **Each pull request's current state**, from the forge, via the `Plan:` marker.
   The run's stored pull request is read directly and accepted only if its body
   carries `Plan: <id>` on a line of its own and an implementer opened it — the
   two tests `marked_pr` applies; anything else falls through to `marked_pr`'s
   own scan. (A scan per plan took over ten minutes for 48 plans; the direct read
   takes about fifteen seconds.) A stored `merged` that the forge now shows `closed` is reported as `closed`,
   source `forge`. A marker the forge cannot find is `no-marked-pr`. A forge that
   cannot be read leaves the row as-of and says so in the footer.
2. **`audit`'s capability probe** for the rows in either class, in a separate
   `probe` column, quoted in `audit`'s own vocabulary. `audit` itself refuses to
   grade a `done` plan; plan 0061 D2b asks for the probe on exactly those rows, and
   it is the only place that refusal is lifted. The ledger's own columns never
   assert whether a plan was built, and `probe` is path evidence with all the
   limits `docs/plan-triage.md` lists — six of six paths present for both `0025`
   and `0021`, one fully done and one not started.

## The stage timeline (plans 0196, 0225)

Every row of `--format json` also carries `submitted_by` and `stages`, a
timeline of who filed the plan and how each of its seven stages went — the
columns above answer "what is the newest state", this answers "what happened
at each stage, and when, and how long it took". The table format is
unchanged; this is JSON-only.

`stages` is an object keyed `submitted`, `approved`, `test`,
`implementation`, `ci`, `review`, `merged` (always this order and this
set), each `{name, started_at, completed_at, failed_at, state, reason,
attempts, attempt_started_at, budget_seconds, over_budget, seconds, tokens,
failures, pr, note}`. Two more keys sit on the row itself, beside `stages`:
`total_seconds` and `tokens_total` (D5, below).

- **`state`** is `empty` (never attempted), `running`, `completed`, `failed`,
  or `unknown` (the stage's source could not be read — `reason` says which;
  never shown as `empty`, which would say nothing happened rather than "could
  not tell").
- **A stage with more than one attempt** (a retried dispatch, several review
  rounds, a rerun test lane) reads by one rule: state and reason come from the
  **newest** attempt — an earlier failure followed by a later success is
  `completed`; the reverse is `failed`. `started_at` is the first attempt's
  start; `completed_at`/`failed_at` is the newest attempt's own end.
  `attempts` is the count collected (`0` for an empty stage), so a first-try
  success reads differently from a retried one. **A stage reads `failed`
  only when nothing live is still working the plan** — an unresolved `ci`
  wait reads `running` instead, because a fix pass in flight is not the same
  fact as a red build that nobody is touching. The same holds for a fix
  session that exited non-zero but still pushed: `review_loop` goes on to
  the next CI wait and review round rather than stopping there, so that
  session alone does not get the last word — the stage reads `running`
  while its dispatch's lease is still live, and `completed` once the
  dispatch reaches a pull request that was not itself abandoned.
- **`seconds`** is the time spent IN the stage — never estimated, and
  `null`, not `0`, for anything that was never logged. What it means differs
  by stage (D3):
  - `submitted`: the filing pull request opened to merged.
  - `approved`: the plan's landing on `main` to the start of its first
    dispatch; `null` if it was never dispatched.
  - `test`: unchanged from plan 0196 — every `lane_run`'s own span, combined
    per lane then across lanes.
  - `implementation`: the sum of every implementer SESSION's own exit
    `seconds` (not the dispatch's), so `attempts` counts sessions, not
    dispatches — a dispatch with five fix passes reads `attempts: 5`, where
    it used to read `1`.
  - `ci`: the sum of every finished CI wait's own `waited`.
  - `review`: the sum, over the plan's dispatches, of each
    `review-dispatch` phase to the next `review-round` phase on the SAME
    lease — a round still awaiting its verdict adds nothing, and when that
    next round is `ci-failure` (no reviewer ran), this `review-dispatch`
    adds nothing either: it does NOT fall through to a later, unrelated
    round, which would count a fix pass and a CI wait as review time.
  - `merged`: the newest `review-approved` phase at or before the merge, to
    the merge.
  - `tokens` **sum the finished attempts only** — a still-running attempt
    contributes nothing, so a first attempt still in flight has
    `tokens` all `null`, never `0`.
- **`budget_seconds`** is the bound ONE attempt gets (never a stage total, so
  a retried stage does not read as over budget for time already spent and
  done): the repo's `config/impl-bounds.conf` minutes for `implementation`,
  the per-round review dispatch timeout for `review`, `bin/fleet-lane`'s
  `SPAWN_TIMEOUT_SECONDS` (1800) per lane run for `test` (the bound the timed
  `lane_run` attempt really has, not `fleet-meet`'s 900), the wait Forgejo's own
  CI history bounds for `ci` (only while a wait is actually running — a fix
  pass that outlasts a PRIOR wait's bound is not a slow build, so
  `over_budget` on `ci` stays `null` outside that one case), and `null` for
  `submitted`/`approved`/`merged`, which have none. `over_budget` is `true`
  only while `state` is `running` and `now - attempt_started_at` exceeds it,
  `false` while running within it, `null` otherwise — so a reader never has
  to pick a basis itself.
- **`approved`** and **`merged`** are still point stages (no duration of
  their OWN start-to-end): `approved` is when the plan file reached `main`;
  `merged` is the marked pull request's own merge time. Neither becomes a
  `running` stage — their waits are `seconds` here and plan 0226's
  `waits_on`, never a state change that would move an approved plan on a
  reader that only polls six fixed names.
- **`failures`, `pr` and `note`** (plan 0225 D4), on every stage:

  | stage | `failures` | `pr` | `note` |
  |---|---|---|---|
  | `submitted` | failed filing attempts (only when a forge search ran) | the filing pull request | always `null` |
  | `approved` | always `0` | always `null` | always `null` |
  | `test` | failed lane runs | the lane's own pull request (`lane_run.pr`) | `"test lane, PR #N"`, or `null` |
  | `implementation` | failed sessions | the marked pull request | `"PR #N opened"`, `"PR #N opened, then K fix passes"`, or `null` without a pull request |
  | `ci` | failed CI waits | the marked pull request | `"failed K times"`, or `null` |
  | `review` | reviewer rounds that did not approve (never a `ci-failure` round — no reviewer ran it) | the marked pull request | see below |
  | `merged` | always `0` | the marked pull request | always `null` |

  The `review` note lists the rounds that did not approve, oldest first, as
  `"round R: B blocking"` (`B` is that round's own `findings_high`), joined
  by `"; "`, at most the last four, ending with `"; approved in round R"`
  when the newest reviewer round approved. `null` with nothing to list.
  A note is always a plain sentence — never a clock time, which the app
  reads as written and would show in UTC on a reader who is not.
- **A dead dispatch is not `running`.** A lease with no terminal record is
  called `running` only when its own heartbeat liveness verdict says so
  (`fleetlib.is_orphaned`), never from the dispatch's own `state` field — the
  gap that let a lease read as running for 14 hours after its orchestrator
  died (plan 0179, 2026-11-03).
- **`review`**'s `state`/`reason`/`attempts`/`tokens` are unchanged from plan
  0196: it merges three sources in time order, newest wins — the `review`
  table's own round verdicts, talos's `review_attempt` stops (a usage limit, a
  no-verdict round, a budget stop), and the orchestrator's own
  `review-stopped` phase (its fix-round bound exhausted). It is `completed`
  once the newest of these approved the head; `failed` when the newest is a
  stop with no later approval. Only `seconds`/`failures`/`pr`/`note` are new.
- **`ci`** is built from the phase log of the plan's dispatches: each
  `ci-resolved` entry is a finished attempt (`ok` when its own `state` is
  `success`), each `ci-timeout` is a finished, failed one, and `ci-none` is
  not an attempt at all. A live wait reads `running` with the current
  `ci-bound` as its budget; a failed wait with no live dispatch behind it
  reads `failed`. A wait that is still `ci-waiting` on the newest dispatch,
  whose lease has since died without ever resolving it, reads `failed`
  too, reason "the CI wait never resolved and the lease died" — never
  `empty` (as if CI had not been attempted) and never an earlier, now-stale
  success. A plan with a dispatch that logged no phases at all (the
  pre-2026-09-09 shape) reads `unknown`, even when a LATER dispatch of the
  same plan has a full phase log — never `empty`, which means phases were
  logged and none of them were CI.
- **`test`** combines every `lane_run` row of the plan, grouped by `runner`
  (one group per lane) and combined per lane first, then across lanes: any
  lane whose newest run failed makes the stage `failed`, naming that lane;
  else any lane still running makes it `running`; else every lane's newest
  run having passed (`pr-opened`) makes it `completed`.
- **`tokens`** is always `{input, output, cache_read, source}`.
  `source` is `"session"` (Claude sessions, linked the way `dispatch_session`
  links a lease and `review.session_uuid` links a round),
  `"lane"` (a test lane's own Claude `usage` object inside
  `lane_run.usage_json` — a non-Claude lane's shape is not parsed, so its
  tokens are `null`, `source: "not recorded"`), `"partial"` (some finished
  attempts carried usage and others did not — the fields sum what was
  recorded), or `"not recorded"` (none did; the three numeric fields are
  `null`, never `0`). `ci`'s own tokens are always the `"not recorded"`
  object — nothing CI does is a Claude session.

### Two row totals (D5)

- **`total_seconds`** is `merged.completed_at` minus `approved.completed_at`
  — the whole span from landing to merge — `null` when either is missing.
- **`tokens_total`** is the input plus output tokens of the
  `implementation` and `review` stages, leaving out a stage whose `source`
  is `"not recorded"`; `null` when both are. Cache reads are left out, the
  same way Lynceus leaves them out of its own total.

### A worked example: eunomia 0220 (open, PR #1502, not yet merged)

One dispatch, five implementer sessions (four failed, the fifth opened the
pull request), five CI waits (three of them failed) and two reviewer
rounds, neither approving:

```
implementation: seconds 3298, attempts 5, note "PR #1502 opened, then 4 fix passes"
ci:             seconds 9660, failures 3, note "failed 3 times"
review:         seconds 1387, failures 2, note "round 4: 10 blocking; round 5: 14 blocking"
test:           pr 1501 (its own lane run, a different pull request from implementation's)
approved:       seconds 197 (landing to the first dispatch)
```

devicerepo 0019 (merged, PR #84) shows the other two point-adjacent numbers:
`merged.seconds` 10,393 (the newest `review-approved` phase to the merge)
and `total_seconds` 39,911 (landing all the way to merge).

**`submitted_by`** is `"intakeapp"` when the plan's filing pull request body
starts with intakebot's marker (`Filed by intakebot from an accepted business plan`),
`"cli"` otherwise, and `null` when no filing pull request could be found.
`submitted_by_user` and `submitted_by_name` (plan 0224 D4/D5) carry the
filer's forge user id and display name when intakebot's own filed-by comment
named one, `null` otherwise — JSON-only, like `submitted_by`.

**No forge request by default (plan 0224).** With neither `--verdict` nor
`--with-filings`, `submitted` and the two filer keys are read from
`bin/fleet-pulls`' own pull-request index in `fleet.db`, never the forge:
the landing commit `approved` already read (below) names the pull request
that landed it, and that pull request's indexed row, when one merge-time
check confirms it is the right one, answers `submitted` directly. One of
six reasons explains `state: "unknown"` otherwise — `no pull-request index
in this fleet.db` (the tables don't exist), `the pull-request index has not
finished its first read` (they do, but no sweep has completed one yet),
`the landing commit names no pull request` (the commit that added the
plan file is not an ordinary merge, or was never found at all),
`the pull-request index has not read this far yet` / `pull request #N is
not in the pull-request index` (the two ways a named pull request can be
missing from the index, told apart by whether the index's own
`complete_through` is before or after the landing), and `pull request #N
does not match the landing commit` (the indexed row is not `merged`, or its
`merged_at` is more than 60 seconds from the landing commit's own time — a
wrong join would show another pull request's wait and another person's
name under this plan, so it reads `unknown` instead). The top-level
`pull_index` object in `--format json` names the index's own state —
`absent`, `unread`, or `ok` — and when it last succeeded and how far a full
walk has read, the same three facts `fleet-pulls status` reports.

**`--verdict` and `--with-filings` still cost a forge read for `submitted`.**
Finding a plan's filing pull request by a forge SEARCH (rather than reading
the one the landing commit already names) has no cheap index to search by
changed file, so it only runs under one of those two flags; `submitted` and
the two filer keys then come from that search instead of the index, with
`parse_body` (`bin/fleet-pulls`) run on the chosen pull request's body
directly, same as the index would have stored. Every other stage never
needs the forge, flags or no flags.

## What a plan is waiting on (plan 0226)

Every row of `--format json` also carries `waits_on`. Lynceus (plan 0054)
puts a plan on its Active table when it is not `null`, and draws the kind.

**The key.** `null` exactly when the plan file's own `status` on `main` is
`done` or `abandoned` — Lynceus puts a plan on its Completed table on that
alone, so a plan whose work merged while its file still says `ready` must
stay visible. For every other plan, `{kind, stage, since, detail, pr}`:
`kind` is one of `merge`, `running`, `question`, `not_closed`, `draft`,
`failed`, `held`; `stage` is the name of the stage (one of the seven
`stages` names, above) the wait is shown under; `since` is when this state
began, or `null` when that time was not recorded — never a guess; `detail`
is one or two plain sentences, never a clock time, and never a question's
or a finding's own text (both can quote source, and Lynceus is published);
`pr` is a pull-request number or `null`.

**The plan's marked pull requests.** Every `pull_request` row of this
repository whose `plan_marker` is the plan's id (`bin/fleet-pulls`' own
index, already loaded for `submitted`), plus the dispatch record's own `pr`
when the index has no row for it and the dispatch itself saw a merge or a
close — never when it did not, which is why a pull request is called
`open` only from an index row. The **open** one is the lowest-numbered row
whose state is `open`; the **settled** one is the highest-numbered row
that is not open — the same pull request `fleet-watch`'s own
`newest_closed_marked_pr` would pick, because usagebar 0001 has one pull
request that merged and a later one that was closed, and the dispatcher
calls that plan rejected, waiting on a redispatch, not merged.

**The seven kinds, checked in this order — the first that applies wins:**

1. **`merge`**: the newest dispatch logged `review-approved` after its last
   `review-round`, logged no `steward-end`, and its pull request is not
   merged or closed in the index. Waits for the owner's own merge.
2. **`running`**: the newest dispatch's lease is live, or a lane lease of
   the plan is live — never a dispatch's own `state` field or the lack of a
   terminal record, the same heartbeat liveness verdict every stage above
   already uses (the gap that read a lease as running for 14 hours after
   its orchestrator died, plan 0179).
3. **`question`**: the newest dispatch logged a `plan-question` phase with
   no `answered` phase after it.
4. **`not_closed`**: no open marked pull request, and the settled one is
   merged — whether the plan file says `ready` or `draft`, because a merged
   pull request is a fact about the code and a status is a word in a file. When
   the newest hold event for the plan is a `partial` one, `detail` adds the fixed
   sentence `PR #N records that part of the plan was left undone.` It never
   quotes the PR body or the event's text (plan 0271): the ledger is published,
   and the Remainder line restates the technical plan.
5. **`draft`**: the status is `draft` (checked after `not_closed`, so work
   that merged under a draft is never read as merely "not dispatched yet").
6. **`failed`, closed without merge**: no open marked pull request, and the
   settled one is closed and not merged. The plan dispatches again only
   after a fresh redispatch comment on that pull request.
7. **`failed`, a stopped dispatch**: the newest dispatch's outcome is
   `failed`; or it has no terminal record and nothing is live; or an open
   marked pull request exists and nothing is live. The stage and the
   sentence follow whichever of a review stop, an unresolved CI timeout, or
   the dispatch's own last phase is the newest signal; a known pull request
   adds whether the index shows it open, never a guess.
8. **`held`**: everything else — a `dependency_hold` row (`fleet-depsd`'s
   own table, refreshed every cycle), else the plan's newest `plan-blocked`
   event (the only record of an OVERLAP hold, which never reaches
   `dependency_hold` at all), else "no hold is recorded".

**Why `blocked.json` is never one of these sources.** It is written only by
a dispatcher cycle that scanned plans, so it has no entry at all for a
repository that cycle skipped (every eunomia plan, on a cycle that saw a
red `main`) and no entry for a `draft` plan ever. The same facts live in
`fleet.db` instead: a pull request's own state in the index, a hold in
`dependency_hold`, or the newest `plan-blocked` event — read on the
ledger's one connection, never a second one and never `blocked.json`.

**Without a working pull-request index** (`pull_index.state` other than
`ok`), every kind is read from the dispatch record alone: a dispatch
outcome of `merged` gives `not_closed`, `closed` gives the
closed-without-merge `failed`, and a marked pull request that no dispatch
names is not seen at all — no sentence here claims a state that was not
actually read.

## `--with-filings`

Also reads the forge for the filing pull request of each plan already listed
(filling `submitted_by` and the `submitted` stage, same as `--verdict`), and
appends one row per plan file added by an **open** pull request that is not
yet on `main` at all — a plan still being filed, with no entry otherwise.
Such a row has `status: "in-review"`, every column `--verdict` would otherwise
set left `null`, `stages.submitted` `running`, and every other stage `empty`.
The default output (no flag) is unchanged, so an existing reader sees no new
rows appear under it.

When the forge cannot be read for this (no token, or the listing fails),
no `in-review` row is added — the same as when none exist — but
`forge.filings_error` names what happened, in both formats, so a reader can
tell "none" apart from "could not tell."

## `--format json`

The shape a service serves: `scope`, `db` (state, path, detail), `pull_index`
(plan 0224: `bin/fleet-pulls`' own index state, never a forge read of its
own), `rows` (one object per table row, keys equal to the column names, plus
`probe` under `--verdict`, plus `stages`/`submitted_by`/`submitted_by_user`/
`submitted_by_name`/`waits_on`, see above), `counts`, `unmatched`,
`unattributed`, `out_of_scope`, `errors` and `notes`. `plan-graph` (0047)
already publishes the node set; this adds the outcome per node rather than a
second graph. `tests/test_plan_ledger.py` parses both formats and asserts
every row and value agrees.

## What this cannot do

- **It never writes a plan's status.** The tool best placed to "just fix" the
  twelve is exactly the tool `docs/plan-triage.md` forbids to: #292 flipped six
  plans on evidence revbot proved wrong twice.
- It cannot say a plan was built, in either direction. A merged pull request is a
  fact about a pull request.
- It cannot see a run the collector has not ingested, and a lease with no repo or
  plan id (`unattributed`) is counted and never joined.

## First run, 2026-09-21

Against `main` and the live `fleet.db` — 48 plans of this repository, 75
dispatches, 40 of them another repository's:

| | 2026-09-17, by hand | 2026-09-21, `ledger` |
|---|---|---|
| `claimed` | 12 | **12** — the same count four days on; nothing new has appeared |
| `stalled` | 2 (`0045`, `0057`) | **2 (`0057`, `0063`)** |

What the hand-built join could not have shown:

- **`0045` left the class**: re-dispatched and merged as #479 four days after
  the join was built. A join that ran once reports a state that has since changed.
- **`0063` joined it**: `status: ready`, a session that exited 0, a pull request
  #470 opened — and the run failed anyway (*"no verified marked PR … still says
  `status: ready`"*). The hand version chose its two classes from what it happened
  to surface and would never have looked for a plan that *did* open a pull request.
- **`0057` is `status: done` and `stalled`.** Its plan file was flipped after the
  failed run; both statements are on one row, which is the point of a ledger.
- **Both stalled plans' pull requests are merged on the forge** (`--verdict`:
  #443 on 2026-09-17, #470 on 2026-09-19). The dispatch failed and a person
  finished it — so `stalled` names a run that did not complete, and says nothing
  about whether the work shipped. `audit`'s probe on the same two rows says
  `undecidable` for `0057` and, for `0063`, reports a declared path
  (`launchd/org.eunomia.fleet-snapshot.plist`) missing from `main` while its pull
  request is merged. Those two answers are not reconciled here on purpose; they
  are the reason the ledger carries no built-or-not column of its own.
- **No plan with a merged run is anything but `done`**, and `0057` is the only
  `done` plan whose newest run did not merge. Where a record exists, the claim
  and the record agree except on the row the class names.
- Across every plan that has runs, review rounds sum to 31 and implementer time
  to about 13.7 hours (49,470 s).

`claimed` should shrink only if hand-built plans stop appearing after the
dispatcher was armed. Twelve on the first run and twelve four days later is the
baseline; a thirteenth would be a finding about how work actually gets done
here, and belongs in front of the owner rather than in a column.

## Plan 0278: the test stage's budget

The test stage times the `lane_run` attempt, which `bin/fleet-lane` bounds by
`SPAWN_TIMEOUT_SECONDS` (1800), not by `fleet-meet`'s timeout. `_TEST_LANE_BUDGET_SECONDS`
in `bin/fleet-plan` is 1800 and a test asserts the two are equal.
