### bin/fleet-db-migrate

declared

**Purpose.** Creates every table the fleet's schema owners define in the
shared database, so a reader that refuses a missing table finds it. Applies
each owner's own schema definition (never a copy of it) and that owner's own
additive migration step, and nothing else.

**Exit codes.**
- `0`: every owner's schema applied (or, under `--dry-run`, listed).
- `1`: at least one owner failed to load or apply; the others are still applied.
- argparse's own exit 2 on malformed CLI arguments.

**Writes.**
- Database (path from `FLEET_DB`, else the fleet's data area; created if
  absent): additive `CREATE ... IF NOT EXISTS` and the review table's
  add-missing-column step only. Never drops, deletes or removes a column.
  The collector's derived tables and its schema version are not touched.
- `--dry-run` writes nothing and does not create the database file.
- No event, no forge interaction. Stdout: one `ok <owner> (<n> tables)` or
  `FAILED <owner>: <error>` line per owner.

