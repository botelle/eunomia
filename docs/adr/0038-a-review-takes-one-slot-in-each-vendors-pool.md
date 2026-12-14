# ADR-0038 — A review takes one slot in each vendor account's pool, and the owner sets each pool's size

- **Status:** Accepted
- **Date:** 2026-12-08
- **Deciders:** the operator (owner/merger)
- **Amends:** [ADR-0016](0016-a-review-stopped-by-a-usage-limit-may-be-retried-by-mopsus.md) §4 ("at most one retried review runs fleet-wide" becomes one pool per vendor account). [ADR-0028](0028-a-reopened-usage-limit-drains-the-reviews-it-stopped.md) §3 (the one slot the drain stays outside is now the pools; the drain stays outside them, and ADR-0028's Why stands). ADR-0016 §§1–3 and §§5–7, and ADR-0028 §§1, 2, 4 and 5, are unchanged
- **Spec-impact:** `SPEC.md` Principle 4's third exception says "one at a time". It becomes "one slot per vendor account in use, up to that account's `review_slots`", with a Revisions entry. Plan 0324 makes that change, in its own `docs` link ahead of plan 0320 (ADR-0014 §3). Plan 0320 adds the `review_slots` key and builds the pools
- **Relates:** [ADR-0018](0018-a-review-the-review-path-could-not-run-may-be-resumed.md) §4 and [ADR-0021](0021-a-review-that-ended-without-a-verdict-is-retried-once.md) §2 (they share ADR-0016 §4's slot, so they share the pools), plan 0189 (the queue's worker), plan 0258 D5 and plan 0259 (the "mopsus wants the slot" marker), plan 0320 (the work), plan 0324 (the `SPEC.md` change)

## Context

Outside a drain, the fleet runs one unattended review at a time.
`bin/fleet-plan-review`'s worker, driven by `fleet-depsd`, and mopsus's
quota, no-verdict and review-path retries and its probes take the same lock,
`locks/review-retry.lock` (ADR-0016 §4, plan 0258 D5). A worker that finds it
busy marks its job `held`. A drain (ADR-0028) runs beside it under its own
`review-drain.lock`, up to `review_drain_concurrency` retries at once.

The lock exists so that mopsus's quota retries and the queue cannot both
spend a subscription that is about to reach its limit. That risk belongs to
one vendor account. A Claude review near its limit says nothing about a
codex review. The one lock serialises every vendor behind every other.

What it costs, read from `fleet.db` on 2026-12-08:

- 40 jobs were `queued`, and the oldest had waited 1.5 hours.
- Over three days, 200 holds read "mopsus's review-retry slot is held", and
  66 more read "mopsus is waiting for the review slot".
- In the past week, 71 plan reviews were found already standing when the
  worker reached them. They had been dispatched by hand while they waited.

The owner has been dispatching 8 to 16 reviews in parallel by hand, without
trouble. On 2026-12-08 the owner agreed to replace the single slot with
per-vendor pools: "agreed on 5, let's work on that plan".

## Decision

**1. One pool per vendor account.** The accounts are the ones `fleet-quota`
meters: `claude` and each entry of `VENDOR_ACCOUNTS` (today `codex`,
`gemini` and `muse`). An account added there gets a pool with no other
change.

**2. Every spend that took the one slot takes pool slots.** This covers:
- a dispatch from the review queue;
- a mopsus quota, no-verdict or review-path retry, and an interrupted
  dispatch's resume;
- every mopsus probe.

The spend takes one slot in the pool of each account its seats may spend.
The seats are every seat the spend may run, not only the ones it expects
to. Their accounts are resolved the way `bin/orchestrator`'s
`runner_account` resolves a seat's meter account. A probe takes one slot in
its model's account. A seat that spends no subscription, such as an API key
or a local model, takes no slot. A seat whose account cannot be determined
before it runs takes a slot in every pool. That is the safe side, as
`seat_spend`'s `SEAT_UNKNOWN` already is.

A drained retry (ADR-0028) takes no pool slot. It stays outside the pools as
it stayed outside the one slot, for ADR-0028 §3's reason: a drain lasting
hours must not hold up the probes and retries that share them.
`review_drain_concurrency` still bounds it. The owner confirmed this on
2026-12-08: "yes is fine".

**3. All or nothing, and never waiting while holding.** A spend that needs
two pools takes both slots or neither. It never holds one pool's slot while
it waits for another's. A spend that cannot get every slot gets none, and it
releases any it took.

**4. A spend that missed is not starved.** A spend that missed names every
pool it needs. While that is fresh, the queue starts no newer job in any of
those pools. In the queue, a waiting job holds back younger jobs. For mopsus,
the "mopsus wants the slot" marker (plan 0259), now per pool, holds back the
queue. Spends end within their review timeout, so the pools it needs empty
and it gets in. mopsus's own spends are not held back by a waiting queue job.
They come from the stops and due probes a reset leaves, a bounded number, so
they can delay a waiting job but not starve it. This is a trade. While a two-account spend waits, a free
account it needs starts nothing newer, so that account can be held behind a
busy one until the waiting spend gets its slots. A spend that needs one
account holds nothing back on any other.

**5. The owner sets each pool's size.** The sizes are the fleet-config
setting `review_slots`, one value per account. Each value is at least 1 and
at most a ceiling held in code. The starting value is 3. The owner changes it
in Lynceus. No environment variable or committed file sets it. A size change
applies to the next spend, and spends already running finish.

**6. The gates still decide.** A closed gate holds that account's work however
many slots are free. A slot is a bound on concurrency. It is never permission
to spend. The one spend a closed gate does not hold is its own reset probe
(ADR-0016 §3, `docs/quota-gate.md` D4), because an answered probe is how the
gate reopens. The probe still takes its slot. It permits nothing else: a
retry behind that gate still waits for the gate to open. A
`vendor:<account>` gate has no reset probe, and this record adds none: it
opens by the meter or by the owner (`docs/quota-gate.md` D4).

**What survives from ADR-0016 §4.** The first new stop still ends the sweep for
that account. A retry that stops at the limit again holds every other retry on
the same account until the next reset. It no longer holds retries on other
accounts.

**What is still not permitted.**
- Spending behind a closed gate because a slot is free. A gate's own reset
  probe is not that: it is how the gate opens, and it is unchanged.
- Holding a slot while waiting on another pool.
- A pool size of 0. Pausing an account is its gate's job. `dispatch_cap`
  bounds only `fleet-watch`'s orchestrator dispatch, and the review queue and
  mopsus do not read it. This record adds no fleet-wide review pause.
- A pool size set anywhere but `fleet-config`.

## Why

The gate is the guard against overspend, and the slot was a second guard on
the same risk, drawn too wide. Drawing it per account keeps what it was for.
Two spends on one account near its limit still cannot race each other past
the gate any faster than the pool allows. A free account is no longer held
behind a busy one, except behind an older spend that needs both.

Three is the starting size because the owner's hand-run parallelism of 8 to
16, across two accounts, had no trouble, and three per account is below that.
It is a setting so the owner can move it without a pull request.

All or nothing is what makes two pools safe. A spend that held the `codex`
slot while waiting for `claude`, beside another that held `claude` while
waiting for `codex`, would block both forever. Taking nothing until
everything is free cannot deadlock. But it lets one-account spends keep a
pool busy forever, so a two-account spend could wait forever. §4 closes that
by holding newer spends out of the pools it needs. Skipping ahead without it
starves; strict order across all pools would hold every account behind the
busiest. §4 is the middle: it holds only the accounts the waiting spend needs.

**Not covered, as before.** A review dispatched by hand, by a person or a
session running `dispatch-review.py`, takes no slot. The orchestrator's own
first-attempt review loop takes none either, and nor does the review loop of
`orchestrator --resume` that a resume request starts: mopsus holds slots only
while it writes that request. None of them took ADR-0016 §4's slot. Bringing
them under the pools is a separate decision.
