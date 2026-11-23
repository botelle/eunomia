### bin/fleet-followups

declared

**Purpose.** Meant to run hourly, on a per-repository timer
(`config/followups.conf`, hours; `-1`, the default for every repository,
is off): re-checks the open `Follow-ups from review of #N` issues
(implementer-authored, in enrolled repositories whose timer is due)
against `main`, at most `followup_triage_batch` per run, with one
read-only model session per issue, under the repo's `followup_triage`
seat (`bin/fleet-models`, plan 0186 — independent of `mediator`; falls
back to `sub-sonnet` when unset). It posts one wrapper-written triage
comment per issue, stamps that triage's items into `followup_item`
(severity, verdict, evidence, `current`), and acts on the issue's CURRENT
decision (plan 0241) — `close`, `keep` or `fix`, however it was made (a
comment, or a Lynceus `POST` on `bin/fleet-depsd`) — for every enabled
repository, whether or not that repository's own triage timer is due. See
`docs/followups.md`.

**Exit codes.** `0` on a run (including a paused one, one with every
repository off, which reads nothing from the forge, and one that lost the
lock), `2` on a refused runner, a bad timeout or no token. `fleet-followups
agreement` exits non-zero, with nothing created, when `fleet.db` or its
`followup_decision_change` table is missing.

**Writes.** Issue comments, each with a hidden marker so re-reading it
never acts twice; on `close`, ticks the `gone` items and closes the issue
(never on an issue already closed, by any means, and never reopening one).
`followup_item`/`followup_issue`/`followup_decision`/
`followup_decision_change` (owned here, created by `fleet-db-migrate`).
`followup-triaged` and `followup-closed` events, and one page per run that
triaged anything; a decision whose act has failed 3 times pages once more
and is not retried until a new decision resets the count. After a
completed run, the time of that run for each repository it covered, in a
small state file under the fleet directory (a refused run records
nothing, so the timer stays due). It opens no pull request and never acts
outside a decision recorded in `followup_decision`.

