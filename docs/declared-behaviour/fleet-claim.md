### bin/fleet-claim

declared

**Purpose.** Grants, activates, pulls from a pool, or forcibly takes over a
lease — this fleet's resource-locking record (see the Lease record shape
below). Four mutually exclusive modes: `--assign`, `--activate`, `--next`,
`--takeover`.

**Exit codes.**
- `0`: success in every mode, including the idempotent case where
  `--assign` finds a matching lease this session already holds and reports
  its existing id rather than erroring.
- `1`, grouped by cause:
  - `--assign`: the resource argument isn't valid JSON; its `type` isn't
    one of the known resource types; `globs` present but not a list; a
    `role` present that isn't `integrator`; `integrator` used on a
    resource type that doesn't support it, or with no repository named, or
    with no explicit holder (a pool row must never silently become an
    integrator lease); a second live integrator-role lease already exists
    for that repository (one per repository); a live lease already exists
    on the exact same resource held by a different holder; the lease store
    has unreadable files (fails closed rather than risk missing a real
    conflict); a lease-id collision on allocation.
  - `--activate`: the lease id isn't found; the lease is assigned to a
    different holder than the caller (activation verifies, it does not
    acquire); the lease is already released.
  - `--next`: the resource type isn't known; no unclaimed pool row of that
    type exists; every candidate pool row was claimed by a competing
    puller before this one could take it.
  - `--takeover`: the lease id isn't found; the lease is an unclaimed pool
    row (must be claimed with `--next` instead, to preserve
    oldest-first fairness); the lease, re-checked under lock, turns out
    not to be orphaned after all (its holder is still live).
  - No session identity is set for the caller, or it isn't validly shaped;
    a lease-id argument isn't lease-id shaped.
- argparse's own exit 2 on malformed CLI arguments (the four modes form a
  required, mutually exclusive group).

**Writes.**
- One lease record per grant (path shape: a directory of one JSON file per
  lease, named by resource type and a slug), written under the lease's own
  lock. Fields as in the Lease record shape below.
- An orphan marker file for the lease, removed (not created) by
  `--activate`/`--takeover` on this session's own lease, clearing a stale
  flag an external sweep may have left.
- A per-session liveness file, touched (created/updated with no content)
  by `--activate`, `--takeover`, and a fresh pool claim via `--next`.
- Lock files used purely for serialisation: one per lease, one per
  repository's integrator role, one per resource, one per pool type.
- Events emitted (always lease-scoped): `lease-assigned` on `--assign`;
  `lease-activated` on `--activate` and again on `--next` (the pool-claim
  case carries a `detail` noting it arrived via the pool, the
  direct-activation case does not — `UNDECIDED:` these two call sites
  produce structurally different `detail` for the same event type, which a
  consumer distinguishing "how was this activated" needs to know);
  `lease-takeover` on `--takeover`, `detail` naming the previous holder.
- Stdout: the acted-on lease id, printed after the durable write.
- No database table, no forge object.

