### bin/fleet-pkill

declared

No argparse — this program hand-parses its arguments; usage errors take
the same `sys.exit`-to-stderr path as every other refusal, not a distinct
argparse code.

**Purpose.** Three modes: `--register <pid>` records a pid, at spawn
time, as belonging to the caller's session; a bare substring signals every
currently matching process the caller can prove it owns; `--session <sid>
--reason "<text>" [--killer <value>]` is a cross-session, human-triggered
kill for a session that has stopped responding to itself. Ownership in
the default mode is proven either by the process being a live descendant
of the invoking shell, or by a prior registration matched against the
process's start time (which survives process-title rewriting and still
catches pid reuse). All signalling is a termination signal only; this
program never touches a lease.

**Exit codes.**
- `0`: a registration succeeds; a default-mode kill signals or finds
  already-gone at least one owned, matching process; `--session` mode
  signals (or finds already-gone) the target and successfully records the
  outcome.
- `1`: a default-mode kill matches nothing owned (no match, every match
  unproven, or every signal attempt met a permission error); every other
  refusal below.
- `3` — `--session` mode only: the target was successfully signalled (or
  already gone), but recording the outcome to the event ledger then
  failed — the kill happened but is unrecorded.
- `1`, grouped by cause (`sys.exit`): usage errors; `--register` given no
  valid session identity, a non-integer pid, an orphaned invoking shell
  (refuses to treat the process supervisor as an ownership root), a pid
  that isn't currently a live descendant, or a pid that vanished before
  its start time could be captured; the process table unreadable;
  `--session` mode — a reason exceeding a fixed size cap, a reason
  matching a secret-shaped pattern (checked before anything is signalled),
  a malformed session id, no record of that session, no host binding for
  it, an unreadable binding file, the bound pid no longer alive, the
  bound pid alive but its start time no longer matching (pid reuse,
  refuses rather than risk signalling an unrelated process), the pid
  bound to more than one session at once (refuses rather than guess), the
  target resolving to the caller's own session (this mode is
  cross-session only, by design), or no permission to signal the target.

**Writes.**
- One registration file per registered pid (path shape under the
  session's own area of the fleet's state tree), holding the process's
  start-time string. A later default-mode kill (or another registration)
  prunes entries whose pid is no longer alive or whose start time no
  longer matches, as a side effect of the ownership check.
- `--session` mode appends one `session-killed` event to the fleet's
  shared event ledger, `detail` carrying the target session, pid, the
  operator-supplied reason, the attributed killer, and how that
  attribution was determined. It never touches the target session's own
  lease or ledger files.
- No forge object, no database table. The only subprocess is a read of
  the system process table.
- Stdout: a registration confirmation; a kill/already-gone line per
  owned match, naming only the executable's base name, never its full
  command line, so a secret embedded in a command line is never echoed.
  Stderr: one line per matched-but-unowned process, permission-denied
  lines, and a note when the invoking shell has already exited.

