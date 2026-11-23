### bin/fleet-rebase

declared

**Purpose.** Rebases an open pull request's head branch onto the base
branch in a fresh temporary clone and force-pushes it with a lease, so CI
runs again on the new head. Runs on one pull request by hand, or as a
sweep that acts on the owner's `rebase` comments. It refuses, saying which
check failed, when the pull request is merged, closed, not based on the
default branch or from a fork; when any undismissed approval exists; when a
live session lease holds the branch or its plan, or the lease ledger is
unreadable; when the branch already contains the base; when the rebase
conflicts; or when the rebase delta touches only plan files, because CI
would then skip the `CI / tests` suite and leave the new head without that
status; or when the rebase delta is empty.

**Exit codes.**
- `0`: the branch was rebased and pushed, would be (`--dry-run`), or was
  already current; a sweep that completed.
- `1`: a refusal, another instance holding the lock, or a sweep that could
  not read a repository or post a reply.
- `2`: a sweep started without its repository list or the owner's numeric
  id, or no token from the author-role helper.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- Force-with-lease push of the pull request's head branch only, never
  against an approved pull request and never a bare force.
- In sweep mode, one reply comment per owner request acted on, starting
  with a line `rebase: <comment id>`. Not under `--dry-run`.
- A non-blocking lock file in the fleet's lock directory.
- A temporary clone, removed on every path. It touches no shared checkout,
  pin or worktree.
- Reads the forge, the lease ledger, and the repository over ssh. Adds no
  event type and dispatches no review.

