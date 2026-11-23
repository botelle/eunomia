### bin/fleet-status

declared

**Purpose.** Primarily a read-only report: joins lease records with
liveness state and derives which active leases are orphaned. Never reaps,
releases, or reassigns anything — orphaning is reported, not acted on; the
one state it does write is a once-only "this orphan has been announced"
marker.

**Exit codes.** `0`: normal completion with no event-emission failures.
`2`: malformed flags. `1`: printed after the full report is produced, if
one or more of this run's own event emissions failed — a broken event
ledger degrades awareness, not the report itself.

**Writes.**
- An orphan marker for a lease, created the first time it is observed
  orphaned (gating a one-time event), recreated if the holder was later
  seen alive and has since gone quiet again (a new orphaning), and
  deleted again on a genuine heartbeat resume so the next real death
  re-announces.
- Event `lease-orphaned` on each newly observed orphan, under the lease's
  own lock so a racing takeover cannot land between the marker write and
  the event.
- With `--budget`: for every active budget-type lease, compares its
  declared token allotment against actual usage read from the fleet's
  database, and emits one `budget-checkpoint` event per lease (advisory
  only, never a refusal).
- Stdout (or `--json`): a table, or object, of lease id, resource type,
  state, holder, orphaned flag, last-known-alive time, TTL, creation
  time, and note; with `--budget`, each budget lease's used and allotted
  token counts and where that usage figure came from.

