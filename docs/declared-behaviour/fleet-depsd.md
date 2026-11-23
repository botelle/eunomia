### bin/fleet-depsd

declared

**Purpose.** The table owner for an owner attestation that satisfies an
`external:<slug>` entry in a plan's `depends_on` (plan 0180), and (plan 0181)
a resident service, `serve`, that re-checks every held plan when a watched
repository's main moves or the owner attests a slug. Subcommands:
`attestations [--json]` and `serve [--once [--dry-run]]`. There is no
`attest` or `revoke` subcommand, and no library function writes
`dependency_attestation` outside `serve`'s own authenticated POST/DELETE.

Plan 0189 extends `serve`'s own `POST /webhook/forgejo` (the same signed
route plan 0181's `push` handling already answers) with a `pull_request`
branch: a lifecycle delivery (opened, reopened, a push onto the PR's own
branch, or taking it out of draft) persists a `plan_review_job` row
through plan 0188's existing `bin/fleet-plan-review` queue — reading the
pull request's CURRENT head from the forge, never trusted from the
delivery's own `head` field — before answering `202`, and never dispatches
one itself. `serve` (resident) runs a SECOND worker loop, on its own
thread, that reconciles a bounded slice of
the enrolled registry (a resumable cursor in `fleet.db`, recovering a
missed delivery) and then claims and dispatches a bounded worker pass
through `bin/fleet-plan-review`'s own `_claim_jobs()`/`_dispatch_one()` —
never a restated claim or dispatch path. This loop is deliberately separate
from the one that triggers `recompute()`, so a slow or waiting review can
never delay push processing. See docs/depsd.md and
docs/plan-review-dispatch.md.

**Exit codes.**
- `0`: `attestations` printed its listing; `serve --once` completed one
  `recompute()` pass; `serve` (resident) returning after a clean shutdown.
- `1`: `attestations` on an unreadable store; `serve` (resident) refused to
  start because its service lease is held elsewhere, or the lock file is
  held by another instance on this host.
- `2`: argparse's own code on a missing or unrecognised subcommand
  (including `attest`/`revoke`, which do not exist), or a configuration
  value outside its accepted range (a wildcard bind address; a poll interval
  outside 60..3600 seconds).

**Writes.**
- `attestations` and `serve --once --dry-run` write nothing; `attestations`
  opens the database read-only (`mode=ro`).
- `serve`'s `recompute()` owns `dependency_hold` and `dependency_scan`
  outright, replacing one repository's hold rows in one transaction per
  pass, and never deletes a repository's rows on a read failure. It also
  deletes both tables' rows for any repository no longer in `repos.conf`'s
  dispatch list, so a dropped repo's holds do not go on satisfying the
  attestation POST's "cited by a held plan" check forever.
- `serve`'s POST/DELETE on `/api/v1/attestations[/<slug>]` are the only
  writers of `dependency_attestation`/`_change`, gated by a same-host peer
  check and a bearer token read from a configured helper's stdout — held in
  memory only, never written to disk, argv, a log or a response.
- Plan 0241: `GET /api/v1/followups`, `GET /api/v1/followups/agreement` and
  `POST /api/v1/followup-decisions`, behind that SAME peer check and attest
  token. All three read and write exclusively through
  `bin/fleet-followups`'s own functions (`SCHEMA`, `record_decision`,
  `record_api_decision`, `api_followups`, `agreement`) — this file restates
  none of `followup_item`/`followup_issue`/`followup_decision`/
  `followup_decision_change`'s storage. The POST reads its body to exactly
  its `Content-Length`, capped at 64 KiB; an oversized or lengthless body is
  `413` and the connection is closed.
- `serve` writes a wake file per `(repo, plan)` whose last hold clears,
  under the fleet state directory's `wake/` spool, for `bin/fleet-watch` to
  consume.
- Plan 0250: a verified `push` delivery to `main` of ANY repository listed in
  `config/repos.conf` (the full registry `_enrolled()` reads, not only a
  `dispatch` one) writes `<fleet dir>/pin-wake/advance` — one file, always
  the same name, holding the latest repository and the time — for
  `launchd/org.eunomia.fleet-pin-advance.plist`'s `WatchPaths` to start
  `fleet-pin-advance` on. A write failure is a logged `WARN`, never a failed
  delivery. `serve` (resident) also reads `<fleet dir>/pin-advanced`'s
  modification time and size, at least every five seconds — never its
  content — and sets the dirty flag when it changes, so a pin
  `fleet-pin-advance` just moved is re-checked against every held `pin:`
  dependency without waiting for the poll backstop.
- `serve` (resident) takes a `service` lease on `<host>:fleet-depsd`, keyed
  by this machine's hostname (never `FLEET_DEPSD_BIND`'s address), and
  heartbeats it; releases it on SIGTERM.
- Plan 0189: a signed `pull_request` delivery whose `action` is one this
  file treats as lifecycle-worthy, for an enrolled repository, writes one
  `plan_review_job`/`plan_review_job_change` row pair — through
  `bin/fleet-plan-review`'s own `_enqueue()`, the one writer plan 0188
  already established, never a second one here. `serve` (resident) also
  owns `plan_review_reconcile_cursor` outright (one row, advanced one
  bounded slice of the enrolled registry per pass) and, through
  `bin/fleet-plan-review`'s own `_claim_jobs()`/`_dispatch_one()`, claims
  and may dispatch plan-review jobs the same way that file's own `worker`
  subcommand does — this file adds no second writer of `plan_review_job`
  either. One check runs only here, between the claim and `_dispatch_one`:
  `bin/orchestrator`'s `review_quota_hold`, which `_dispatch_one` itself
  never calls — holding (no attempt spent) while the owner's
  session/weekly/model gates are closed, since this wake, unlike a
  hand-run `fleet-plan-review worker`, fires unattended. It also never
  reclaims the one job still ready after holding it within the SAME pass,
  so a transient failure spends at most one of `MAX_DISPATCH_ATTEMPTS`
  before the next, separately-timed pass.
- Forge: beyond `recompute()`'s own reads, a `pull_request` delivery reads
  the pull request once (its current head) and, unless it is already a
  draft, closed or merged, its changed-file list (to confirm the change is
  plan-only before any row is written); the reconciliation pass pages
  through each chosen repository's open pull requests (bounded per pass —
  see docs/depsd.md) and reads every one's changed-file list the same way;
  a dispatched job may post a plan review to the pull request under the
  fleet's existing reviewer identity, exactly as `bin/fleet-plan-review
  worker` posting one itself would.
- Subprocesses: plan 0189's worker pass, through `bin/fleet-plan-review`'s
  own `_forge()`, runs the SAME token helper `bin/orchestrator`'s own
  "authoring" role does (`FLEET_AUTHOR_TOKEN_CMD`) — the write-scoped
  credential every forge call in that file makes, read or write — and
  holds it in memory for the rest of this process's life, cached once by
  `_forge()`'s own module-level singleton — a FOURTH in-memory credential
  beside `recompute()`'s own read-only watch token and the webhook secret
  and attest token documented above, and the only one of the four that can
  write to a repository. A dispatched job, through
  `bin/fleet-plan-review`'s `_dispatch_one()` and `bin/orchestrator`'s
  `dispatch_review()`, spawns `dispatch-review.py` as a subprocess (given
  `--post --no-followups`) — this is the one place that actually posts the
  review; this process never reads or logs that credential itself, and
  never reads a verdict from the subprocess's own output, only from the
  forge afterward (`bin/fleet-plan-review`'s own `_dispatch_one`).
- Stdout: `attestations` prints one line per attested slug (slug, latest
  actor, note) or the `--json` array, and `no dependency_attestation rows`
  when the table is empty; `serve --once` prints the holds and wakes it
  recorded (or, with `--dry-run`, would have); `serve` (resident) prints one
  line per webhook delivery (its id, the repository and the outcome code —
  never a header or the body), one per refused attestation write (the
  peer address only), and one per bounded worker pass that claimed at least
  one plan-review job (how many, and how many completed without raising).

