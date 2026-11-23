### bin/fleet-ci-stress

declared

**Purpose.** Runs plan 0113's concurrency measurement outside any model
session. `round` pushes one scratch commit to three `ci-stress` branches,
waits for their CI, and records which jobs overlapped; `rebuild` writes the
same record for a round that already ran, from the forge's task list alone;
`gate` reads the records and states whether the measurement's Gate passes.
A person starts it; nothing schedules it.

**Exit codes.**
- `round`: `0` recorded, the round counted, every job green. `1` recorded,
  but a job is not green or no two full-suite jobs on different branches
  overlapped (the round does not count and is rerun). `2` refused or failed
  before a record could be written: the queue is not empty (or could not be
  read), a branch already exists, a record already exists without
  `--replace`, the push failed, the token helper failed or names an admin
  helper. `3` the wall-clock bound expired; no record. `130`, `143`, `129`:
  interrupted by SIGINT, SIGTERM or SIGHUP; no record.
- `rebuild`: `0` record written. `2` refused: a named run is absent from the
  task list, the runs are not the three branches of that round, or they
  disagree on the commit.
- `gate`: `0` the Gate passes. `1` it does not. `2` a record is unreadable.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- One JSON record per round, `round-<kind>-<n>.json`, under the evidence
  directory (default `docs/ci-evidence/0113/`): kind, round, the scratch
  commit and its tree, the commit it was built on, every task's id, run
  number, workflow, name, branch, result and interval, the overlapping pair
  or null, and whether the round counts. An existing record is not
  overwritten without `--replace`. `gate` writes nothing.
- On the forge (`round` only): three branches `ci-stress/0113-r<n>-{a,b,c}`
  created by one atomic push to the checkout's remote, and deleted again on
  every exit path that can be caught. A branch that cannot be deleted is
  named on stderr. No pull request, comment, status, or setting is touched.
- Reads the forge's branch, commit, commit-status, task and run lists with
  the implbot token from a helper command. The token stays in memory and in
  an Authorization header; it is never in argv, a file, or any output.
- Stdout: the record's path (`round`, `rebuild`) or the verdict lines
  (`gate`). Stderr: refusals and progress. No event emitted; no database
  write.

