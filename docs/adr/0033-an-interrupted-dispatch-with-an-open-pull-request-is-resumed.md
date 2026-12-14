# ADR-0033 — An interrupted dispatch that has an open pull request is resumed by mopsus, at most twice per head

- **Status:** Accepted
- **Date:** 2026-11-13
- **Deciders:** the operator (owner/merger)
- **Amends:** [ADR-0016](0016-a-review-stopped-by-a-usage-limit-may-be-retried-by-mopsus.md) "What is still not permitted": "retrying a review that stopped for any other reason" and "any retry of the implementer's work" no longer cover a stop §1 below names. §§1–7 of ADR-0016 are unchanged
- **Amends:** [ADR-0018](0018-a-review-the-review-path-could-not-run-may-be-resumed.md) §1 and "What is still not permitted": the probe still decides whether a review-path gate closes, and no longer decides whether a failed review dispatch may be resumed at all
- **Amends:** [ADR-0030](0030-a-review-held-by-a-closed-gate-resumes-itself.md) §1, §3 and §6: mopsus writes the request, on this record's bound, once the gate is open
- **Amended 2026-11-17 by the owner** — §4 and "What is still not permitted": a held review also resumes when its seat has moved off the closed account, and a seat set to a list may resume on another member of the list
- **Amended 2026-11-18 by the owner** — "What is still not permitted": any seat may be set to a list, the implementer's included, and the seat's type is separate from the list. §4: the first exception is worded as eunomia#1602 built it (per position, not per seat)
- **Amended by:** [ADR-0036](0036-a-stopped-run-restarts-itself-on-a-new-head.md) — "What is still not permitted": "Resuming failed work" no longer covers a review-bound stop or a fix session that pushed nothing, once a new head lands on the open marked pull request, within `auto_respawn_limit`
- **Spec-impact:** `SPEC.md` Principle 4 gains an exception, with a Revisions entry, in a `docs` pull request after this one (ADR-0014 §3)
- **Relates:** [ADR-0012](0012-a-transient-failure-may-release-its-own-lease.md) (unchanged: no lease is released here), plan 0195 (the work this replaces), `tests/test_stop_scenarios.py` (each stop, rehearsed)

## Context

A stopped dispatch keeps its lease. When it has a pull request, ADR-0012
forbids releasing that lease, and ADR-0016 and ADR-0018 resume it for two
causes only. Every other stop waited for the owner's `respawn`, whether the
work had failed or had only been cut off.

## Decision

**1. An interruption is resumed. Failed work is not.** An interruption is a
session or a review cut off by something outside the work: a model-backend
error, a usage limit, a rejected credential, a session killed by a signal, a
review that did not run, a forge or a token helper that did not answer. Failed
work ran to its end and produced nothing acceptable: a session that pushed
nothing or exited saying so, a plan left `ready`, a review bound exhausted, a
session the fleet timed out.
The list in `bin/mopsus` is the definition. A stop joins it only with a
recorded example and a row in `tests/test_stop_scenarios.py`.

**2. The evidence is the stop's own reason, and the pull request read from
the forge.** A reason that does not name its cause is not resumed. The fix for
such a stop is to make the orchestrator say why.

**3. Only onto an open marked pull request, and never by releasing the
lease.** mopsus writes the resume request of ADR-0016 §6, after it records
`review-requeued`. `fleet-watch` respawns the orchestrator on the same branch
and pull request. ADR-0012 stands.

**4. A cause that names a gate waits for that gate.** A usage limit closes the
stopped account's gate, as a `quota` stop does. A rejected credential closes
the credential gate, which only the owner opens. A review held for a closed
reviewer gate waits for that gate. Nothing is resumed while its gate is
closed.

*(Amended by the owner, 2026-11-17. Two exceptions.*

*A review held for a closed reviewer gate is resumed while that gate is still
closed when no seat at the held position spends on an account whose gate is
closed
(worded 2026-11-18 as eunomia#1602 built it; it read "no longer spends on
it"). eunomia#1602 built this for a seat the owner moved. A seat that cannot be judged still waits for
the gate (ADR-0030 §1).*

*A usage-limit stop on a seat set to a list still closes the stopped member's
gate, and does not wait for it: the seat resolves to another member that
qualifies now. Plan 0237 builds list seats; none exists yet. With no other
member that qualifies, the stop waits for the gate.*

*A usage-limit stop on a seat set to one runner, and a rejected credential,
still wait for their own gate.)*

**5. At most twice per repository, pull request and head, and six times per
pull request.** At either limit mopsus escalates. A wait is not an attempt.

**6. Only in `mechanical` mode,** the mode in which mopsus acts without being
asked.

**What is still not permitted.** Resuming failed work; resuming a plan that
has no open marked pull request; releasing a lease that has work behind it;
any retry inside the orchestrator's own process; changing the reviewer or the
implementer to get past a limit.

*(Amended by ADR-0036, 2026-12-07. "Resuming failed work" read without exception. It still holds at the head the work failed on. A run stopped on an exhausted review bound, or on a fix session that pushed nothing, may now be restarted by `fleet-watch` once a new head lands on its open marked pull request, under ADR-0036's conditions and limit. Nothing here changes what this record resumes.)*

*(Amended by the owner, 2026-11-17. A seat may be set to a list of runners
instead of one (an Auto seat, plan 0237). Resolving such a seat picks a member
that qualifies now, so a retry or a resume may run on a different member than
the stopped attempt did. That is the seat resolving as the owner set it, and
it is not switching reviewer. A seat set to one runner still resumes on that
runner. What stays forbidden is changing what a seat is set to in order to
get past a limit: only the owner changes a seat.)*

*(Amended by the owner, 2026-11-18. The note above read "it is not switching
reviewer", which left the implementer's seat unstated. It holds for every
seat: the implementer, the mediator and the tester may each be set to a list,
and a list seat resolving to another member is not "changing the reviewer or
the implementer". A list may be drawn by tier (Complex, General, Focused, Light) or be any
list the owner names. The list says which models may hold the seat. The seat's type
says how whichever member holds it is started: writing the repository,
reading it, or reading its documents. A list does not change a seat's type,
and a member the seat's type cannot start is not in the list. Plan 0247
defines the seat types. ADR-0006 §7 (zone) and ADR-0011 §3 (provenance)
still apply to whichever member holds the seat.)*
