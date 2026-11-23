### bin/fleet-meet

declared

**Purpose.** Runs a test lane's pull-request files against an implementation
pull request's head, in a confined runner, and writes one findings document.
Invoked as `fleet-meet <owner/repo> <plan-id> --impl <pr> [--lane <pr>]...
[--dry-run]`. A lane runs only after the fleet's human position has approved
the lane pull request at the exact commit that will run; nothing of an
unapproved lane is imported. Every test gets one outcome — pass, fail, error or
skip — and a skip is never counted as a pass. It only reads the forge: it posts
no comment, status or review.

**Exit codes.**
- `0`: a findings document was written, even one full of failures or of
  lanes that were refused for their paths or timed out (findings are output),
  or a dry run completed.
- `1`: a host-level failure, and no document is written — the sandbox tool is
  missing or its start-up probe failed, a forge read or listing ended on an HTTP error status,
  the object store could not fetch — or the implementation pull request is not
  open or merged, is not authored by the author role, or lacks a `Plan: <id>`
  line of its own, or a named lane is not a lane of that plan.
- `2`: a usage error, including argparse's own exit 2.
- `75`: "later, unchanged, this may pass" — no lane has an approval by the
  human position at its current head, the review list could not be read, or a
  forge read failed in transport (timeout, connection refused or reset, DNS).
  Nothing ran and no document is written.

**Writes.**
- One document under the fleet work area, at
  `meetings/<plan>/<first 12 hex of the implementation head>/findings.json`,
  validated against `config/meeting-findings.schema.json` before it is renamed
  into place; its path is printed on standard output. A rerun for the same head
  keeps the old document beside it as `findings.<its generated_at>.json`.
- Nothing else durable: each lane's worktree and scratch directory are removed
  when its run ends, and no process carrying the run's nonce outlives it.

**Shape.** By reference to the schema. Per lane: the pull request, the
approved head, the branch, the runner, the prompt hash and whether it was
verified against the `lane_run` row, who read it and when, the files, the run
outcome (`ran`, `timeout`, `collection-error` or `refused`) and one entry per
test with `outcome` (`pass`, `fail`, `error`, `skip`), the raw pytest outcome,
the redacted reason and the source path. `comparable` is true only for two or
more lanes whose verified prompt hashes are equal. `all_passed` is false when
any skip, failure, error, unread or refused lane exists.

