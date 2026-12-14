### bin/fleet-plan-review

declared

**Purpose.** A durable queue and bounded worker so every open pull request's
review — code, test lane or plan filing (plan 0258) — survives the session (or
worker run) that opened it:
`enqueue <repo> <pr>`, `status`, `worker`.

**Exit codes.**
- `0`: `enqueue` queued the job or found it already tracked; `status`,
  whatever rows it found or didn't; `worker`, whatever it claimed, including
  zero jobs.
- `1`: `enqueue` could not read the pull request or its head sha from the
  forge; any command whose authoring token could not be resolved.
- argparse's own exit 2 on a missing or unknown subcommand or an invalid
  argument.

**Writes.**
- Claim order (plan 0320): `queued` jobs by `created_at`, every other claimable
  job by `updated_at`, then `created_at`; `_claim_jobs` takes an `exclude` set of
  ids and an `only` id, and `_peek_jobs` reads the next candidates without
  writing anything.
- Database (`plan_review_job`, keyed uniquely on repo, pull request and
  head sha; `plan_review_job_change`, its append-only history, one row per
  transition with an actor and a timestamp): `enqueue` inserts a `queued`
  row if none exists for that exact head; `worker` claims ready rows
  (`queued`, `held`, or an abandoned `claimed` row past its TTL) and moves
  each to `held`, `claimed`, `done`, `superseded`, `skipped`, or `failed`
  after re-reading the pull request, its changed-file list and its CI
  status from the forge. A job that passed every check and only lacks a review
  slot (plan 0320) goes back to `queued` with action `wait` and the reason
  `waiting for a review slot: <blocked pools>; needs <every pool it needs>`,
  never `held`, and no attempt is spent: a queued job is claimed in arrival
  order (`created_at`), a held one by when it was last touched
  (`updated_at`). A dispatch whose latest `review_attempt` outcome
  at a pending ordinal is `quota`, `no-verdict`, `budget` or `auto-hold`
  (plan 0264 D3: an Auto reviewer seat that held) is `mopsus`'s own retry
  territory (`MOPSUS_OWNED_OUTCOMES`): the job stays `held`, never counts
  a dispatch attempt and never reaches `failed` at `MAX_DISPATCH_ATTEMPTS`
  — only `bin/mopsus`'s own sweeps retry it.
- Which jobs are taken and held (plan 0258): a draft that is not a test lane
  (`agent/tests/<plan>/<runner>` with `fleet-meet`'s `lane_problem` clean) is
  `skipped`; a lane is taken though it reads as a draft. The reviewer position
  is resolved per claim: a lane at `_lane_review_seat`, else prose-only
  `plan_reviewer`, else `code_reviewer`; seats map to accounts by mopsus's
  order-based rule. A job is `held`, never dispatched, while a live
  orchestrator lease covers its plan (checked before the slots and again
  inside them — this narrows the race with the orchestrator's own review, it does
  not close it), and while `FLEET_REVIEW_CMD` is set and the pull request is lane
  code. Dispatch is in two steps: the check step keeps every check, then takes
  one slot in the pool of every vendor account the job's seats may spend
  (`bin/reviewslots.py`: every active ordinal of the position, not only the
  pending ones), all or none; the spend step is the dispatch call and its
  outcome writes, run while the slots are held. A fresh mopsus marker naming a
  pool the job needs, or a pool full, leaves the job waiting (`queued`). A
  hand-run `worker` runs both steps inline, one job after another. `eunomia/meeting`
  is ignored by the CI hold. The dispatch timeout is
  `_review_dispatch_timeout(repo, position)`: 6,000 s, or 9,600 s when the
  seat is a local runner.
- Forge: `worker` posts no review itself; on an eligible job it calls the
  same dispatcher the orchestrator uses, which may post a plan review to
  the pull request under the fleet's existing reviewer identity. A head
  that moves between claim and dispatch supersedes the row and enqueues a
  fresh one for the new head rather than posting against stale content.
- No event. Stdout: `enqueue` prints the job id and whether it was newly
  created; `status` prints one line per row (or the same as JSON with
  `--json`); `worker` prints how many jobs it claimed.

