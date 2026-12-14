# `eunomia/plan-status` — a marked PR must settle its plan (plan 0212)

`bin/fleet-deps once` keeps a fourth commit status, context
`eunomia/plan-status`, on the head of every open PR into `main` in each
repository it scans, beside `eunomia/deps`, `eunomia/meeting` and
`eunomia/plan-lint` (see [deps-status.md](deps-status.md)). It is red when a PR
carries `Plan: <id>` but neither sets that plan to `status: done` nor says the
build is partial and where the remainder is recorded, so a hand-built PR can no
longer merge and leave its plan stuck at `ready` without anyone deciding it.

## The rules

| The PR | State | Description |
|---|---|---|
| base is not `main` | no status | |
| no `Plan:` line | `success` | `no Plan: line` |
| each `Plan: <id>`: the PR changes the plan file and it reads `status: done` at the head | `success` | `plan <id>: ready → done in this PR` |
| the plan is already `done` or `abandoned` at the base | `success` | `plan <id> is already <status> on main` |
| body has `Plan-partial: <id>` with a non-empty `Remainder:` | `success` | `plan <id> partial — remainder: <text>` |
| `Plan-partial: <id>` with no `Remainder:` line | `failure` | `Plan-partial: <id> needs a Remainder: line` |
| plan file unchanged, or changed to anything but `done` | `failure` | `plan <id> stays <status>: set it done, or add Plan-partial: <id> and Remainder:` |
| no plan `<id>` on `main` | `failure` | `plan <id> is not on main` |

With several `Plan:` lines each must pass; the description names the first
that fails. Any unreadable read (file list, tree, blob, statuses page) posts
nothing: never `success` on a guess, never `failure` on one. The `Plan:`
needle is `fleet-watch`'s `MARKER`; `Plan-partial` and `Remainder` are read by
`fleet-watch`'s `partial_remainder`.

The check never changes a plan's status and never comments on or edits a PR:
it says a decision is missing, it does not make it.

## Who posts, and how

`fleet-deps`'s own identity, the agent merger (`mergebot`), checked with
`GET /user` before anything is posted. Never `implbot`: implementer sessions
hold that token, and a status they can post is one they can pass for
themselves. A status is posted only when its state or description differs
from the latest `eunomia/plan-status` *mergebot* created on that head; another
account's status in the same context neither suppresses nor satisfies it.

The pass reuses the changed-file list `decide_plan_lint` already reads (no
extra `list_pull_files` call) and reads plan front matter through the cached
trees-and-blobs path (`_tree_lookup`, `_blob_text`), never `get_contents`.
The base is read only when the head does not already show `done`.

## Which PRs it bites

Hand-built PRs. The orchestrator's `verify_marked_pr` already refuses to carry
forward a PR whose plan the head does not say `done`, so its PRs are green
here. A PR left open by a run that stopped at that check is mergeable by hand
and red here, which is correct. Plan PRs, ADRs and docs carry no `Plan:` line
and are `success`.

## Making it required — an owner step

Advisory until then: red in Minos and on the forge, but merge is not blocked.

1. After the first `fleet-deps` pass on this code has posted
   `eunomia/plan-status` on every open PR into `main` in every dispatch repo,
2. add `eunomia/plan-status` to `main`'s required status contexts. That needs a
   `operator/hosttools` script with `--check` and `--apply`, modelled on
   `forgejo-require-deps-status.sh`.

Done earlier, a PR the pass has not reached is held by a missing context.
