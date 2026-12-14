# ADR-0036 — A stopped run restarts itself when a new head lands on its open pull request

- **Status:** Accepted
- **Date:** 2026-12-07
- **Deciders:** the operator (owner/merger)
- **Amends:** [ADR-0033](0033-an-interrupted-dispatch-with-an-open-pull-request-is-resumed.md) "What is still not permitted": "Resuming failed work" no longer covers a stop §1 below names, once §2's new head exists. ADR-0033 §§1–6 are unchanged
- **Spec-impact:** `SPEC.md` Principle 4 gains this exception, with a Revisions entry, and the closed event set gains `plan-respawn-requested`. Both are made by plan 0306, along with the `auto_respawn_limit` key
- **Relates:** [ADR-0016](0016-a-review-stopped-by-a-usage-limit-may-be-retried-by-mopsus.md) (the resume request this reuses), [ADR-0029](0029-a-finished-dispatch-releases-its-lease.md), plan 0306 (the work), plans 0090 and 0123 (`respawn`)

## Context

A run that stops on failed work keeps its lease, and only the owner's
`respawn` comment starts a successor. ADR-0033 resumes interruptions at the
same head and forbids resuming failed work, because rerunning the same work
at the same head spends money for the same result. A head the run never
handled is not the same work. On 2026-12-07 the owner said yes to "the fleet
could restart a stopped PR itself when a non-fleet push lands on it."

## Decision

**1. Two stops qualify.** The first is a review loop that exhausted its
bound without an approval. The second is a fix session that ran to its end
and pushed nothing. Every other stop is excluded, including a session that
did not exit on its own and every class ADR-0033 resumes. The anchored
patterns in `bin/fleet-watch` are the definition. Adding a stop to them
needs an amendment to this record.

**2. The evidence is a new head.** The run records the head it left when it
stopped. A new head is any head of the open marked pull request, read from
the forge in the same cycle, that is not that recorded head. Who pushed it
does not matter. A stopped run pushes nothing, so a new head came from
outside that run. A stop with no recorded head does not qualify.

**3. Never onto a pull request the owner has settled.** A restart needs all
of these:
- the plan reads `ready` on `main`;
- the marked pull request is open;
- it has no undismissed approval at any head;
- no other live lease names its branch.

Each is read in the same cycle, and a read that fails means no restart that
cycle.

**4. Exactly as `respawn` would, and never a second successor.** The watcher
writes a resume request (ADR-0016 §6) and emits `plan-respawn-requested`
before it acts. The resume-request path then starts the successor, with
every gate a `respawn` passes and a fresh review budget. Only one successor
starts per dead lease. Where the owner's `respawn` comment and a new head
arrive together, the comment wins.

**5. Bounded by the owner.** A restart happens at most `auto_respawn_limit`
times per pull request. This is a `fleet-config` key the owner sets, and `0`
turns restarts off. Restarts the owner asked for with `respawn` do not count.
Past the limit, the watcher pages once and the owner's `respawn` is the
path.

**6. Visible.** Each restart leaves one comment on the pull request. It names
the new head, the head the run stopped at, and the stop's reason.

**What is still not permitted.**
- Restarting failed work at the head it failed on.
- Restarting a run whose plan is not `ready`, whose pull request is closed,
  or whose pull request carries an approval.
- Inferring the owner's intent from the event log, for example from
  `session-killed`.
- Releasing the dead lease other than by the successor's assign-then-retire.
- Any restart past the limit without the owner's `respawn`.
