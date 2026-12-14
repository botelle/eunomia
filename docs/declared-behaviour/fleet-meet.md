### bin/fleet-meet

declared

**Purpose.** Runs a test lane's pull-request files against an implementation
pull request's head, in a confined runner, and writes one findings document.
Invoked as `fleet-meet <owner/repo> <plan-id> --impl <pr> [--lane <pr>]...
[--head <sha>] [--dry-run]`. `--head` is the implementation head the caller read
(the steward triages that head): when the pull request has moved, nothing runs
and it exits `75`, so a document is never written for a head the caller did not ask about. A lane runs only after the fleet's human position has approved
the lane pull request at the exact commit that will run; nothing of an
unapproved lane is imported. Every test gets one outcome — pass, fail, error or
skip — and a skip is never counted as a pass. It only reads the forge: it posts
no comment, status or review.

**Exit codes.**
- `0`: a findings document was written, even one full of failures or of
  lanes that were refused for their paths or timed out (findings are output),
  or a dry run completed.
- `1`: a refusal, and no document is written — the implementation pull
  request is not open or merged, is not authored by the author role, or lacks a
  `Plan: <id>` line of its own, or a named lane is not a lane of that plan. A
  refusal is permanent for that head; callers do not retry it.
- `2`: a usage error, including argparse's own exit 2.
- `4`: a host-level failure, and no document is written — the sandbox tool is
  missing or its start-up probe failed, a forge read or listing ended on an HTTP
  error status, the object store could not fetch, or an uncaught worktree, store or runner
  exception or `Stop`, or a SIGTERM (the steward cancelling the run; the lane
  runner's group is killed and its nonce swept first) (plan 0278 D3). Never exit 1 for a host-shaped failure:
  exit 1 is permanent. Not a refusal:
  a caller retries it, and pages "failed" only after three in a row on one head.
- `75`: "later, unchanged, this may pass" — no lane has an approval by the
  human position at its current head, the review list could not be read, or a
  forge read failed in transport (timeout, connection refused or reset, DNS),
  or `--head` names a head the pull request no longer has.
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
more lanes whose verified prompt hashes are equal. The hash proves equal
prompts, not equal input, so comparability also needs every lane's `lane_run`
row to say `second_turn = 0`: a row with `1` (the lane was sent a line past the
hashed prompt) or with `NULL`, a missing column or no readable row (its second
turn was not recorded) makes the lanes not comparable, and the reason names the
lane (plan 0277). `all_passed` is false when
any skip, failure, error, unread or refused lane exists.

**Plan 0278.** A reviewer's verdict is its latest review that is `APPROVED`,
`REQUEST_CHANGES`, or a `COMMENT` whose body carries the line
`Review-provenance-role: verdict` (talos posts a withholding verdict in `COMMENT`
state); a plain `COMMENT` never replaces a verdict. Per plan item the lanes'
verdict is `disagree` only when one lane is all `pass` and another has a `fail`
(an `error` counts); all-pass against skip-only, and any other mix, is
`inconclusive`. A lane whose run did not end `ran` is left out of the per-item
verdicts and listed in `lanes_missing` with its reason, so `partial` is true. A
`covers` marker argument that is not a string, a keyword argument, or an id over
64 characters is recorded as a bounded `str()` in `covers_unknown` with a
`covers_note`; at most 32 entries per test are kept in `covers` and in
`covers_unknown`.
