### bin/fleet-emit

declared

**Purpose.** Append exactly one event record to the fleet's append-only
event ledger — the single write path every other fleet tool that emits an
event goes through.

**Exit codes.**
- `0`: event appended; the record just written is printed to stdout.
- `2`: the positional event type is missing, or an unrecognised flag is
  given.
- `1`, grouped by cause: an event type outside the closed set (rejected
  rather than silently accepted); no actor available (no session identity
  set and none given explicitly); a lease-scoped event given without a
  lease id, or a non-lease-scoped event given one (the record shape
  requires a null lease for the latter); a detail argument that isn't
  valid JSON, or valid JSON that isn't an object (the raw value is never
  echoed back, in case it is a mistyped credential paste); the rotation
  archive target for this second already exists.

**Writes.**
- The event ledger: appends one compact JSON line per call, under an
  exclusive lock on a companion lock file. Before appending, repairs a
  torn final line (a missing trailing newline left by a prior writer that
  was killed mid-append), then rotates the ledger to a timestamped archive
  once it crosses a fixed size threshold — all while still holding the
  lock, so a rotation racing an append cannot lose data.
- No forge or database write.

**Shape of one record** (see also the Event record table below):
`{"ts", "actor", "type", "repo", "pr", "sha", "lease", "detail"}` — `ts` a
UTC timestamp, `type` one of the closed event-type set, `lease` required
for lease-scoped types and null otherwise, `detail` a producer-defined
object defaulting to empty.

`auto-resolved` (plan 0264 D6) joined the closed set: `bin/fleet-models`
appends one each time a `resolve_auto(launch=True)` call resolves an
`auto-<tier>` seat, never on a read — see `SPEC.md` and
`docs/auto-model-tiers.md`.

