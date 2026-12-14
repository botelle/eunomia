# A plan's dispatch steps

The steps of a plan's dispatch are held once, as data, in
`config/dispatch-steps.json`. `bin/fleet-steps list` prints them, the dispatch
diagram (`docs/diagrams/plan-dispatch-flow.svg`) takes its step boxes from them,
and `tests/test_fleet_steps.py` fails when the diagram and the list disagree.

## What a step is

One step is one box of the dispatch diagram, or a group of boxes that are one
thing to a client (the two tester vendors are one step). The file is
`{"steps": [...]}`; the order of `steps` is the order a client draws them in.
Each step has exactly these keys:

| Key | Value |
|---|---|
| `id` | lowercase words joined by `-`. A client keys on it. Permanent once merged: a step is added or retired, never renamed. |
| `label` | the short name a client shows |
| `boxes` | the titles of the diagram boxes that draw this step, exactly as the SVG has them, in drawing order |
| `lane` | `plan`, `build`, `test` or `meet` |
| `actor` | `agent`, `mechanical` or `human`: the diagram's actor mark |
| `strip` | `always` (every plan passes it), `when-run` (shown only for a plan where it ran) or `never` (drawn, but no record exists for one plan) |
| `stage` | the ledger stage that reports this step, or `null` |

`fleet-steps` checks the file on every read and refuses a bad one with exit 2.
The list holds no run-log phase, table name or state rule: it is sent to clients
outside the fleet. The rules that say which records give a step's state live in
code and in this document (plan 0290).

## How to add a step

1. Add the entry to `config/dispatch-steps.json`, at the place in the order a
   client should draw it.
2. Add the box, with the same `id`, to `docs/diagrams/gen-plan-dispatch-flow.py`.
   The generator stops with exit 1, naming the step, if a box's `id` is not in the
   list or a list step has no box.
3. Run the generator, check it, and copy the output:

   ```
   python3 docs/diagrams/gen-plan-dispatch-flow.py
   python3 docs/diagrams/check-svg-layout.py docs/diagrams/plan-dispatch-flow.svg
   cp docs/diagrams/plan-dispatch-flow.svg docs/docsite/plan-dispatch-flow.svg
   ```
4. Say which records give the step's state: add a row to the table below, and a
   handler in `bin/fleet-steps` (a step with no handler reads `unknown`).

## A step's state (plan 0290)

`fleet-steps show` prints the state of each step for a plan, read from the records
eunomia already keeps. It writes nothing and calls no forge: a pull request's state is
the `pull_request` index's row (`bin/fleet-pulls`). It runs `fleet-plan ledger` once per
call for the four steps the ledger reports.

```
fleet-steps show --repo <owner/repo> [--format json] <plan path>...
fleet-steps show --repo <owner/repo> [--format json] --pull-request <n> [--pull-request <n>]...
```

The first form is for plans on `main`. The second is for a plan whose filing pull request
is not merged: it reads that pull request's records only, and its `id` is `null`.

### The seven states

| State | Meaning |
|---|---|
| `empty` | not reached |
| `running` | in progress |
| `waiting` | a person or a hold must act |
| `completed` | done |
| `failed` | ran and did not succeed |
| `skipped` | did not run and will not |
| `unknown` | its record could not be read. Never `empty`: `empty` says nothing happened |

The strip holds every `always` step in list order, then each `when-run` step that ran.
A `never` step is not reported. `tries` is how many times the step was tried, `0` for
`empty`. `since` is when the step came to its state, or `null` when no record says.

### What gives each step its state

| Step | Record | State |
|---|---|---|
| `planning` | the filing pull request's row in `pull_request` | `completed` when the row exists |
| `plan-review` | the newest `plan_review_job` of the filing pull request that is not `superseded` | `done`: `completed`. `failed`: `failed`. `queued` or `claimed`: `running`. `held`: `waiting`. `skipped`: `skipped`. No job: `empty` while the pull request is open, `skipped` once it is merged or closed |
| `merge-plan` | the same `pull_request` row | open: `waiting`. Merged: `completed`. Closed without a merge: `skipped` |
| `ignition` | the plan's dispatches | `completed` when the plan has a dispatch. `waiting` when the plan is on `main` and has none. `empty` when the plan is not on `main` |
| `implementation-lane` | the newest `branch--` lease's run log | `completed` when it has `routed`. `running` when the lease is live and has no `routed`. `failed` when the lease ended with no `routed`. `empty` with no lease |
| `implementation-session` | the ledger's `implementation` stage | the stage's state |
| `ci` | the ledger's `ci` stage | the stage's state |
| `review` | the ledger's `review` stage | the stage's state |
| `merge-code` | the ledger's `merged` stage and `waits_on` | `completed` when the stage is. `waiting` when `waits_on.kind` is `merge`. Otherwise `empty` |
| `test-lane` | the newest `lane--<plan>--<runner>` run log | `running` while a lane lease of the plan is live. `completed` when the log has `bundle` and no `refused` after it. `failed` when it ends in `refused`, or has no `bundle` and no live lane. `empty` with no log |
| `tester` | the plan's `lane_run` rows | see below. `empty` when no row was spawned |
| `test-pull-request` | `lane_run.pr` | `completed` when a row has a pull request. `skipped` when the tester ended with `no-tests`. Otherwise `empty` |
| `second-approval` | the test pull request's row in `pull_request` | merged: `completed`. Open: `waiting`. Closed without a merge: `skipped`. No test pull request: `empty` |
| `meeting` | the newest of `meeting-done` and `meeting-refused` in the plan's `branch--` run logs | `meeting-done`: `completed`. `meeting-refused`: `failed`. Neither: `empty` |
| `mediator` | the newest `triage--<plan>` run log | reported only when the log has `spawn`. `completed` when `spawn-exit` has `rc=0` and `verified` follows. `running` while the plan's newest lease is live and there is no `spawn-exit`. Otherwise `failed` |
| `follow-up` | the same run log | reported only when the log has `defect-issue-create` or `undetermined-issue-create`. `completed` when the newest one's `status` is 2xx. Otherwise `failed` |

For the four steps the ledger gives, `tries` is the stage's `attempts` and `pull_request`
is the stage's `pr`. `plan-review` reads `done` as "a review was posted and verified",
never as "approved": the verdict stays on the pull request. A lease or a lane is live by
`fleetlib.is_orphaned`, never by the lease's own `state` field (plan 0179).

### The tester's outcomes

A `lane_run` row that spawned the vendor has one of these `outcome` words (written by
`bin/fleet-lane`; `OUTCOMES` there). The tester's state is that of the newest spawned row
of each runner; a row with no `ended_at` is `running` while its runner's lane lease is
live and `failed` when it is not. Across runners `running` outranks `failed`, which
outranks `unknown`, which outranks `completed`.

| Outcome | Where `bin/fleet-lane` writes it | Tester |
|---|---|---|
| `pr-opened` | the result landed as a pull request | `completed` |
| `no-tests` | the vendor's document had no files: it ran to its end and wrote no tests | `completed` |
| `landing-failed` | the vendor's document was good and landing it failed: the tester ran to its end, the failure belongs to `test-lane` | `completed` |
| `vendor-error` | the vendor stopped on an error, or the run stopped after the spawn | `failed` |
| `bad-result` | no document, or one that failed the schema | `failed` |
| `timeout` | the lane killed the vendor on its own time limit | `failed` |
| `quota` | the vendor's own quota stopped it | `failed` |
| `refused`, `capped` | the gate or the cap refused before a spawn: the row is not spawned, so the tester is `empty` | (a spawned row with one of these reads `unknown`) |
| anything else | | `unknown` |

### Could not read

A table that is absent, a run log that cannot be read, a ledger call that fails, or a
pull request index that `pull_request_sync` shows unread (for a row it does not hold)
makes the steps that depend on it `unknown`. The command still exits 0 with the others.
A failed ledger call also leaves `planning`, `plan-review` and `merge-plan` `unknown`,
since the filing pull request's number comes from the ledger's `submitted` stage.

## A step change as it happens (plan 0291)

```
fleet-steps follow [--since <RFC 3339 time>]
```

`follow` prints one JSON line for each step change of each plan, within two seconds of the
run-log line, event or table row that caused it, until SIGTERM or SIGINT. It reads, and only
reads, `work/logs/*.log`, `events.jsonl` and `fleet.db` (the `plan_review_job` and
`pull_request` rows that moved). It never calls `show` or the ledger.

A followed change reports one line. `fleet-steps show` is the authority. Where the two differ, `show` is right.

A line is `{"ts", "repo", "plan", "step", "state", "pull_request"}`. `plan` is `null` for a
change on a filing pull request whose plan is not on `main` (a filing pull request's plan is
known once it has merged, from its `Plan:` marker), and the line then also holds
`filing_pull_request`. A line has no free text. One line, event or row gives at most these
changes, and a line the table does not name gives none (`implementer-exit` has no row on
purpose: a bad `rc` is not a failed stage while a fix pass runs).

| Source | What arrives | Change |
|---|---|---|
| `branch--` log | `start` | `ignition` `completed`; `implementation-lane` `running` |
| | `routed` | `implementation-lane` `completed` |
| | `implementer-start` | `implementation-session` `running` |
| | `verified` with a `pr` | `implementation-session` `completed`, with that pull request |
| | `unverified` | `implementation-session` `failed` |
| | `ci-waiting` | `ci` `running` |
| | `ci-resolved state=success` | `ci` `completed` |
| | `ci-resolved` with another `state` | `ci` `failed` |
| | `review-dispatch` | `review` `running` |
| | `review-approved` | `review` `completed`; `merge-code` `waiting` |
| | `review-stopped` | `review` `failed` |
| | `steward-end state=merged` | `merge-code` `completed` |
| | `meeting-done` | `meeting` `completed` |
| | `meeting-refused` | `meeting` `failed` |
| `lane--` log | `gate-start` | `test-lane` `running` |
| | `bundle` | `test-lane` `completed` |
| | `refused` | `test-lane` `failed` |
| | `spawn` | `tester` `running` |
| | `result` | `tester` `completed` |
| | `spawn-exit` with an `rc` that is not 0 | `tester` `failed` |
| | `pr number=N` | `test-pull-request` `completed`, with pull request N |
| `triage--` log | `spawn` | `mediator` `running` |
| | `verified` | `mediator` `completed` |
| | `defect-issue-create` or `undetermined-issue-create` with a 2xx `status` | `follow-up` `completed` |
| `events.jsonl` | `plan-blocked` | `ignition` `waiting` |
| `plan_review_job` | a row's `state` changed | `plan-review`, by the rule for that state above |
| `pull_request` | a filing pull request opened | `planning` `completed`; `merge-plan` `waiting` |
| | a filing pull request merged | `merge-plan` `completed` |
| | a lane's pull request merged | `second-approval` `completed` |
| | a filing or lane pull request closed without a merge | `merge-plan` or `second-approval` `skipped` |

A filing pull request is a `pull_request` row with `intakebot_marker` set (`docs/fleet-db.md`,
"Pull requests"); a lane's pull request is one named by `lane_run.pr`. Any other pull request
gives no change.

Without `--since` it starts at the end of every file and reports what comes after. With
`--since` it first reports the changes whose `ts` is at or after that time, oldest first,
then goes on. A line with no newline yet is not read until its newline arrives. A caller
that sees the command end starts it again with `--since` set to the `ts` of the last line it
took (a change at that very instant is printed again), and reads `show` for the first
picture. Only one copy runs per fleet directory (exit 3 for a second).
