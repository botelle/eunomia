### bin/fleet-sim

declared

No argparse — this program hand-parses its arguments; usage errors take
the same `sys.exit`-to-stderr path as every other refusal, not a distinct
argparse code.

**Purpose.** Gates booting and shutting down iOS Simulator instances so at
most a reviewed number are booted on a host at once — that number is the
local host's own `sims` limit in the hosts file `bin/fleet-hosts` reads,
never a constant and never defaulted when the host has no row — and every
booted simulator is attributed to the fleet lease that asked for it.
Refuses at capacity or on conflict; never shuts down another session's
simulator to make room. `shutdown` does not consult the hosts file at all:
a simulator can always be shut down.

**Exit codes.**
- `0`: `boot`/`shutdown` completed, including idempotent cases — booting
  an already-booted target just confirms the binding, shutting down an
  already-shut-down one still clears it.
- `1`, grouped: wrong argument count or verb, or a malformed target
  identifier; no active simulator-type lease held by this session on this
  host to boot against; the local host has no `sims` limit on `boot` —
  either no row for it at all, or a row with no `sims` key — named in the
  refusal together with the hosts file (never a fallback to any number);
  the target already bound to another session's active lease (refused on
  both boot and shutdown — this program never reclaims another session's
  binding); every simulator lease this session holds already bound to
  some other target (refuses to silently rebind and orphan the old
  attribution); simulator enumeration failing (refuses to boot blind
  rather than guess capacity); at capacity (lists what's currently booted
  and, where known, which session holds each); the underlying
  boot/shutdown call itself failing (a report of "already shut down" is
  treated as success, not an error).
- `2`: `boot` only — the hosts file itself cannot be read, or parses with
  a fault; the fault is printed, naming its line, before this exit (the
  parser's own exit code, reached by loading it rather than re-parsing).

**Writes.**
- No files of its own; mutates the matching lease's own record, under
  the lease's own lock, to bind or clear a booted simulator's identifier.
- Also holds a whole-host lock for the duration of a boot, so two
  sessions racing to boot the same target can't both pass the
  conflict check and double-bind it.
- Calls the platform's own simulator control tool to actually boot or
  shut down — a real side effect outside the fleet's own files.
- No event, no forge interaction, no database write.
- Stdout: the target identifier, on success.

