### bin/fleet-plan-review

declared

**Purpose.** A durable queue and bounded worker so a plan-filing pull
request's review survives the session (or worker run) that filed it:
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
- Database (`plan_review_job`, keyed uniquely on repo, pull request and
  head sha; `plan_review_job_change`, its append-only history, one row per
  transition with an actor and a timestamp): `enqueue` inserts a `queued`
  row if none exists for that exact head; `worker` claims ready rows
  (`queued`, `held`, or an abandoned `claimed` row past its TTL) and moves
  each to `held`, `claimed`, `done`, `superseded`, `skipped`, or `failed`
  after re-reading the pull request, its changed-file list and its CI
  status from the forge.
- Forge: `worker` posts no review itself; on an eligible job it calls the
  same dispatcher the orchestrator uses, which may post a plan review to
  the pull request under the fleet's existing reviewer identity. A head
  that moves between claim and dispatch supersedes the row and enqueues a
  fresh one for the new head rather than posting against stale content.
- No event. Stdout: `enqueue` prints the job id and whether it was newly
  created; `status` prints one line per row (or the same as JSON with
  `--json`); `worker` prints how many jobs it claimed.

