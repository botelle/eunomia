### bin/fleet-events

declared

**Purpose.** Read-only tail/filter CLI over the same event ledger
`fleet-emit` writes — how a session checks recent fleet activity before
touching shared state. Never takes a lock; reads a complete old or new
file, relying on the ledger's atomic-rename rotation discipline.

**Exit codes.**
- `0`: normal completion, including a `--follow` run that is interrupted
  externally.
- `2`: malformed flags.
- `1`: an unrecognised `--type` value (checked against the same closed set
  `fleet-emit` enforces); an unparseable `--since` value — not a relative
  duration, not a bare date, not a full timestamp, including a
  shape-valid but calendrically impossible date.

**Writes.** None to disk. All output is stdout: one compact JSON line per
matching event (`--json`), or a formatted human-readable summary line.
With `--follow`, keeps the file open across a rotation, detects the
change, and reopens/replays any newly created archive so nothing in
between is skipped, polling on a short fixed interval. With `--since`, may
also read rotated archives whose filename-embedded rotation time is
provably after every event they contain.

