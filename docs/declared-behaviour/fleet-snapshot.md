### bin/fleet-snapshot

declared

**Purpose.** Takes a consistent point-in-time copy of the fleet's shared
database for its backup set, using the database engine's own "vacuum into"
mechanism — crash-safe against a live writer, and a separate schedule and
filename prefix from `fleet-db-snapshot`.

**Exit codes.**
- `0`: snapshot taken and verified; with `--verify`, also confirms backup
  tooling is present and configured.
- `2`: malformed flags.
- `1`: no database at the given path; a snapshot for the current second
  already exists; the new snapshot fails an integrity check (deleted
  before exit). Separately, `1` with `--verify` when the snapshot
  directory is not actually covered by any backup mechanism yet — a
  deliberate "true but unwelcome" report, not a tool malfunction.

**Writes.**
- Snapshot directory (default under the fleet's data area, overridable): a
  timestamped file built directly by the vacuum-into call (which itself
  refuses to overwrite an existing destination, so there is no separate
  partial-file stage).
- Retention: with `--keep N` (default 7; `0` means keep all, unlike
  `fleet-db-snapshot`, where 0 is rejected), deletes the oldest snapshots
  beyond the newest N.
- No event, no forge interaction. Encryption and offsite copying are
  explicitly out of scope, deferred to separate backup tooling.
- Stdout: a summary line (path, size, a row count, integrity status),
  pruned-file lines, and, with `--verify`, a small report on whether
  backup tooling is installed and configured.

