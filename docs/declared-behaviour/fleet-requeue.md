### bin/fleet-requeue

declared

**Purpose.** Hand a failed dispatch back to the watcher. Releases the plan's
dispatch lease only when it is the single live lease for the (repo, plan),
is dead, has a `plan-failed` event newer than its activation, no marked
PR exists (and the forge could be read), and the lease's branch is not on
origin (plan 0275: a pushed branch with no PR, or an unreadable branch read,
refuses; the message names the held-lease routes, including that the PR is
opened as implbot). Never spawns; has no force flag.

**Exit codes.** `0`: released, or `--dry-run` and every check passed. `1`: a
check refused (the message names which), or `fleet-release` failed. `2`:
missing arguments or malformed flags.

**Writes.**
- Via `bin/fleet-release --force`, the one writer: the lease's record set to
  released, its orphan marker deleted, and event `lease-released` with
  `detail` `{forced: true, holder_was}`, actor `EUNOMIA_SESSION` or
  `owner-<user>`.
- Nothing on `--dry-run`.
- Stdout: the lease id, the recorded failure reason, and a line saying the
  watcher re-dispatches under the cap.

