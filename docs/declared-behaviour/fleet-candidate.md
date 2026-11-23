### bin/fleet-candidate

declared

**Purpose.** Builds a scratch merge of a pull request's base and head in a
throwaway git worktree, runs a configured test command against it, and
optionally posts the result as a commit status on the forge. Implements a
"candidate is green" admission check; never pushes to a real branch.

**Exit codes.**
- `0`: build and test succeeded, and the optional status post (if
  requested) also succeeded.
- `1`: build or test failed for a substantive reason (merge conflict, test
  command exited non-zero), including the case where that failure was
  itself successfully posted as a forge status.
- `2`: everything short of producing a verdict — a malformed repository
  argument; a token-helper failure; the pull request unreadable or not
  open; a missing head or base commit; the test command environment
  variable unset (refuses to guess a command); a merge failure with no
  actual conflicting paths (a broken build environment, not a real
  conflict); an internal git-wrapper assertion (including a hard refusal
  if any git call it issues ever contains `push`); a rejected status post;
  a git or test-command timeout.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- No files persist: a scratch git worktree is created under the fleet's
  work area and always removed in a `finally` block, named uniquely per run
  so concurrent builds of the same head cannot collide.
- Stdout: a dry-run line naming the verdict it would post, or the same
  after actually posting.
- Stderr: warnings on any failure, and — with `--verbose` or on a failed
  test — the tail of the test command's captured output.
- Forge object created/modified: with `--post`, one **commit status** on
  the pull request's head commit, `context="candidate"`, `state` one of
  `success`/`failure`, and a description naming the merge base and outcome
  (or a truncated list of conflicting paths). No pull request body,
  comment, or branch is ever touched, and the tool never issues a `git
  push`.
- No event emitted, no database row written.

