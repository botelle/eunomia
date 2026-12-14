# `eunomia/deps` — the dependency hold (plan 0107, ADR-0019 §5)

`bin/fleet-deps once` keeps a commit status, context `eunomia/deps`, on the
head of every open PR targeting `main` in each repository the watcher scans
(the `dispatch` rows of `config/repos.conf`). The launchd unit
`org.eunomia.fleet-deps` runs it every 60 seconds.

## The rules

| The PR | State | Description |
|---|---|---|
| body has no `Plan: <id>` line | `success` | `no plan named` |
| names a plan not on `main`, or on `main` at neither `ready` nor `done` | `failure` | `plan <id> is not on main` / `plan <id> is <status> on main, not ready or done` |
| names a plan whose `depends_on` is unmet | `failure` | `plan <id> waits on <dep>: <detail>` |
| names a plan that is `ready`/`done` with every dependency met | `success` | `plan <id> is <status> on main` / `plan <id> is <status>, its dependencies are met` |
| anything undecidable | `pending` | `cannot read plan <id>`, `cannot read plans on main`, `dependency check failed` |

"Unmet" is `fleet-watch`'s `_plan_dependency_block`, loaded read-only: a plan
id is satisfied at `done` on `main`, a `path:` when the path exists there. A
transient failure reading a `path:` dependency therefore shows as `failure`;
the next pass corrects it.

Plan PRs, ADRs, docs and reverts carry no `Plan:` line and are `success`.
ADR-0019 §2 leaves them to the owner's merge, and this status does not judge
them. It checks nothing about approvals or authorship.

## `pending`, and who is paged

`pending` means the program could not decide: an unreadable plan file or plans
directory, a dependency plan that exists but cannot be read, or a dependency
check that raised. It never posts `success` on a guess. It pages the owner once per episode (the same channel as
`fleet-watch`'s notifications, `FLEET_NTFY_URL`), and pages again only after
the PR has been decided and then goes undecidable again.

An **unreadable or truncated pull-request list** posts nothing: the heads of
the pull requests it did not return are unknown, so there is nothing to post
on. Such a pull request keeps whatever status it had, possibly an earlier
`success`. The owner is paged once per episode ("cannot list every open PR").

A dependency plan that the plans index skipped (its file could not be read)
would read as `dangling`, "no plan … found". For a same-repository plan-id
dependency reported that way, `plans/<dep>.md` is read directly: a 404 stays
`failure`; an unreadable file, or one that exists, is `pending`, `cannot read
plan <dep>`, which pages like any other `pending`.

## Who posts

The token is `FLEET_DEPS_TOKEN_CMD` (default `~/bin/fetch-forgejo-mergebot-token.sh`).
There is no fallback to the implbot token. Before posting, `GET /user` must
return the `agent_merger` login (`mergebot`); anything else refuses the whole
run, posts nothing and pages.

A status is posted only when its state or description differs from the latest
`eunomia/deps` status *mergebot* created on that head — with one exception.
Forgejo's combined and required-context checks take the newest status per
context, whoever created it, so when the newest status in the context on a head
was created by another account, the program posts again even if mergebot's own
latest matches, and pages the owner once per head and context. This holds for
every context the program posts. Only the creator login decides whose status
is newest, never its description or state. An unreadable status list on a
`strict` context posts nothing.

A failed post (any HTTP status but 200/201) is logged and pages once per
repository episode, titled `fleet-deps cannot post`, naming the repository,
context and HTTP status. The episode ends at the first successful post to that
repository.

## When a status is posted (plan 0267)

Two paths run the same per-pull-request function (`_judge`), so a pull request
cannot read `success` from one and `failure` from the other:

- **A delivery.** `fleet-depsd serve` receives the signed `pull_request`
  delivery for a new or updated head and spawns
  `fleet-deps pr <owner/repo> <number>`. That reads the one pull request from
  the forge (never the delivery's own head or body) and posts its contexts
  within a minute of the push. It posts nothing for a repository `repos.conf`
  does not list, a pull request that is not open, or a base other than
  `main`, and it never clears another pull request's pending markers.
  `fleet-depsd` does not hold mergebot's token; the child fetches it through
  `FLEET_DEPS_TOKEN_CMD`.
- **The sweep.** `fleet-deps once`, every 60 seconds, walks every repository.
  It is now the backstop for a missed delivery, a missing webhook secret, and
  a plan merging on `main` that changes the answer for pull requests nobody
  pushed to. It logs one line when it ends (wall time, repositories walked,
  pull requests judged); `pr` logs its own wall time.

Post-on-change makes the overlap harmless; there is no lock between the two.

## The review dispatcher

Per plan 0107 the review dispatcher does not gate on this context: a PR held
on a dependency is still reviewed. ADR-0019 §5 says the dispatcher treats the
context like any other and would not review a held head; the two disagree, and
this unit changes nothing in the dispatcher.

## Making it required — an owner step

1. Install the unit.
2. Run `fleet-deps once` and confirm mergebot's `eunomia/deps` appears on every
   open PR in every watched repository.
3. Only then add `eunomia/deps` to each repository's required status contexts.

Done earlier, a PR with no status yet is unmergeable, and the context blocks
every merge in the fleet until the poster catches up.

## `eunomia/meeting` (plan 0145)

`fleet-deps` also posts `eunomia/meeting`, under `mergebot`, on each open PR's
head, with the same identity check and the same post-only-on-change rule. It is
what shows a lane PR is ready to merge: its tests met the *merged*
implementation and passed.

| PR | state | description |
|----|-------|-------------|
| a lane PR whose meeting passed (`run.outcome` `ran`, at least one test, every test `pass`) | `success` | `met: N passed` |
| a lane PR whose meeting recorded anything else (failure, error, skip, timeout, collection error, zero tests, refusal) | `failure` | the counts or the outcome |
| a PR with no tests marker (no `agent/tests/` branch, no `Tests-for:` line, no changed file under `tests/lane/`) | `success` | `not a lane pull request` |
| a hand-filed tests PR (plan 0249 D1): the only marker is a changed file, every changed file a plain change under `tests/lane/` with none elsewhere, no `Tests-for:` line and no `Plan:` line | `success` | `not a lane: hand-filed tests PR, owner merge` |

**Absent** is a state. No status is posted for a lane with no findings document
at its current head, whose implementation is open or merged at another head,
that was listed in `not_run`, or whose findings document cannot be read (logged
once per pass with its path); and none for a PR with a tests marker that
`fleet-meet`'s `lane_problem` refuses. A missing required status blocks the
merge; `pending` would instead stop the review the meeting itself waits on
(ADR-0002 §2), and `failure` for an unread lane would never clear.

**A long absence pages (plan 0249 D2).** An open PR whose `eunomia/meeting`
stays absent — one of the reasons above — for longer than
`FLEET_DEPS_MEETING_ABSENT_PAGE_H` (default 6 hours; 0 disables) pages the
owner once per episode, naming the repository, PR number, reason and the
time it started. The clock never runs while the lane is only waiting on its
implementation PR: neither before that PR opens nor while it is still open
for review. It starts once the implementation PR has been seen open and is
then gone — merged or closed — or at once for a reason that is not a wait at
all (a marker naming no plan id, a refused lane shape, an unreadable findings
document). A later status, or the PR closing, ends the episode.

`bin/fleet-merge` is this context's one reader: check `t5 meeting` (plan
0228 D4, check 7's rule reused, amended by plan 0249 D1b) requires the latest
`eunomia/meeting` status on a `tests` PR's head to be `success`, created by
the `agent_merger` account, *and* carry a description starting `met:` — the
one `_lane_result` writes for a real meeting result — where `main`'s own
required-contexts check (check 8, issue #1249) asks only for `success` from
any account. The forge and Minos show the latest status whoever posted it;
mergebot accepts only the merger's own, and only when it actually says a lane
met its implementation: D1's `success` and today's `not a lane pull request`
both say only that a PR is not a lane, never that any lane met anything, and
a status outlives a body edit at the same head (rev2bot's H1 sequence, reviewed
on #1634). This is deliberate, not a gap still to close — any account with
write access can post any context, so a `success` from elsewhere certifies
nothing. Since `fleet-deps` posts `eunomia/meeting` only on a change from its
own last status on that head (above), it never posts over a later status
from another account, and such a head stays refused at check `t5 meeting`
until it moves.

The token commands (`FLEET_DEPS_TOKEN_CMD`, `FLEET_MERGE_TOKEN_CMD`) run through
`sh -c`, so a command with arguments works.

### Making it required — an owner step

After `fleet-deps once` has posted `eunomia/meeting` on every open PR, add
`eunomia/meeting` to `main`'s required status contexts on `operator/eunomia`
(`enable_status_check: true`) through hosttools `forgejo-sync-protection.sh`.
Done earlier, a PR that never received the context is held by it.
