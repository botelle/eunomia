### bin/fleet-db-snapshot

declared

**Purpose.** Takes a consistent, dated copy of the fleet's shared database
for the offline tier, using the database engine's own online backup
mechanism rather than a plain file copy.

**Exit codes.**
- `0`: snapshot taken and verified, old copies beyond the retention count
  pruned.
- `2`: unrecognised flags, or a `--keep` value below 1 (rejected explicitly
  — zero would mean "keep everything" and silently fill disk on an
  unwatched schedule).
- `1`: no database found at the resolved path; a snapshot for the current
  second already exists (refuses to overwrite); the new copy fails an
  integrity check, or a leftover write-ahead-log sidecar still holds
  unflushed data when flattening to one file — in both cases the partial
  file is deleted before exit, never left looking valid.

**Writes.**
- Snapshot directory (default under the fleet's data area, overridable): a
  hidden, partial file during the copy, atomically renamed on success to a
  timestamped filename with a prefix distinct from the fleet's other
  snapshot tool so their retention sweeps never touch each other's files.
- Retention: with `--keep N` (default 7), deletes the oldest snapshots
  beyond the newest N once the new one is confirmed good.
- No event, no forge interaction. Stdout: one summary line (path, size,
  a row count from a representative table, integrity status), then one
  line per pruned file.

