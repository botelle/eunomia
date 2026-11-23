### bin/fleet-deploy

declared

**Purpose.** The `homefleet` provider for the `dev` environment: for each
binding in the environments configuration whose host is this machine, it
notices a new commit on the pin's default branch, moves the pin, restarts
the unit through `fleet-svc`'s gate under a `service` lease, verifies the
service's health body (and that its process id changed), and rolls back once
to the last verified commit if verification fails. Subcommands: `validate`
(check a service's deploy manifest), `run`, and `retry` (one cycle for one
binding that ignores the already-attempted skip).

**Exit codes.**
- `0`: `validate` on a manifest with no errors; `run` and `retry` on any
  normal cycle, including a refused, skipped, rolled-back or failed
  deployment (those are reported per binding and paged, never turned into a
  nonzero exit), and "another run is already in progress" (a non-blocking
  single-instance lock).
- `1`: `validate` on a manifest that cannot be read as JSON or fails
  validation.
- Non-zero with a message: an unparseable or invalid environments
  configuration, or `--binding` naming no configured binding.
- `2`: argparse's own code on a malformed invocation.

**Writes.**
- Its own non-blocking lock file.
- A `service` lease held under the session id `fleet-deploy` for the length
  of a deployment, released at the end.
- On a deployment: moves the pin worktree's detached head to the target
  commit, and on rollback back to the last verified commit.
- Events `deploy-started` and `deploy-verified`, written by actor
  `svc:fleet-deploy`, `detail` recording environment, service, binding,
  provider, and the kind of deployment.
- A push notification on a refusal (once per binding, target commit and
  reason), a rollback, a failed rollback, and a needed host preparation,
  through the same channel as the other watchers.
- Marker files recording which refusals have already been paged.
- Never installs dependencies and never restarts a unit any way but through
  `fleet-svc`'s gate. `--dry-run` prints each step and changes and emits
  nothing.
- Stdout: one status line per binding.

