### bin/fleet-release

declared

**Purpose.** Release a lease you hold. Refuses to release another
session's lease unless forced. `--expect-orphaned HOLDER` (plan 0179 D4,
ADR-0029 §3) is the check a caller that is NOT the holder uses — under the
lease's lock it re-reads the record and re-derives orphanhood, the same
re-derivation `fleet-claim --takeover` makes, and refuses unless the lease is
still orphaned and its holder is still `HOLDER`. `--reason TOKEN` is recorded
in the event; `TOKEN` must be exactly `plan-done` or `plan-abandoned`, a
closed allowlist enforced by argparse's own `choices`.

**Exit codes.** `0`: released, or idempotently already released (releasing
twice is not an error). `2`: a missing lease-id argument, a malformed flag,
or a `--reason` value outside the closed allowlist. `1`: no such lease
exists; the lease is held by a different session and force wasn't given; or
`--expect-orphaned` found the lease no longer orphaned, or held by someone
else, re-derived under the lock.

**Writes.**
- The lease's own record: sets its state to released, written under the
  lease's own lock. `--expect-orphaned`'s refusal writes nothing.
- Deletes the lease's orphan marker if present.
- Event `lease-released`, `detail` present when the release was forced
  (`forced`, `holder_was`, naming the previous holder), when `--reason` was
  given (`reason`), or both; absent when neither was given.
- Stdout: the lease id, on success.

