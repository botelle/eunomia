### bin/fleet-svc

declared

No argparse — this program hand-parses its arguments; usage errors take
the same `sys.exit`-to-stderr path as every other refusal, not a distinct
argparse code.

**Purpose.** The sole sanctioned path for starting, stopping, killing, or
reconfiguring a supervised process-supervisor unit, gated on holding an
active service-type lease for that exact unit, and failing closed if it
cannot reach the lease store. Verbs: `status`; the mutating verbs
`start`/`stop`/`restart`/`kickstart`/`bootstrap`/`bootout`/`enable`/
`disable`; `kill [--signal SIG]`; `edit-config [--sync-sha]`; a read-only
`audit` reconciling what is shipped, what is enrolled, and what the local
supervisor actually has loaded — `audit` never installs, loads, repairs,
or enrols anything.

**Exit codes.**
- `0`: `status` always (an unreachable lease store degrades to a
  warning, not a refusal); a mutating verb, `kill`, or `edit-config`
  completing its operation — note this is `0` even when the follow-up
  write of the outcome into the lease record itself fails (see
  `UNDECIDED:` below); `audit` when nothing in scope has a problem.
- `1`: `audit` when at least one in-scope unit has a problem (a reporting
  code, not necessarily a failure of this run); every refusal below.
- `1`, grouped by cause: usage errors; an unreadable enrolment config, or
  one with a row that fails to parse; a malformed unit identifier, or one
  naming a host other than the machine this is running on; a unit not
  enrolled at all; an unrecognised supervisor-domain value configured for
  a row (refused when the enrolment config is read, for every verb
  including `audit` — `system|gui` for launchd, `system|user` for
  systemd); the lease store unreachable (fails closed for every mutating
  verb); no active lease held by the invoking session for this unit
  (distinguishing unclaimed from held-by-someone-else); more than one
  active lease on the same unit with different holders (refuses rather
  than pick one); the underlying supervisor call itself failing or
  returning non-zero; `kill` — an invalid signal name, or the pid the
  supervisor reports right now no longer matching what the held lease's
  binding recorded (refuses rather than risk signalling a respawned
  process), or no permission to signal it; `edit-config` — no gated
  config file configured for the target, or it can't be read;
  `bootstrap` — no installed plist for the unit in the directory its
  domain names (the per-user LaunchAgents directory for `gui`,
  `/Library/LaunchDaemons` for `system`), refused before the supervisor
  is called.

**Writes.**
- The lease record for the resource being operated on: after every
  successful mutating verb, overwrites that lease's binding with the
  current pid, start time, label, a config hash, and the time of the
  bind — never creating or deleting a lease record, and never touching
  the lease's own resource field. When this program runs on a different
  host than the one holding the lease store, the bind is relayed there
  over one reused connection to this program's own internal target, at
  a path under the remote session's own home directory.
- No unit definition files are created or edited by this program —
  the mutating verbs load, enable, or signal an existing on-disk unit;
  `audit` installs nothing.
- Invokes the host's own supervisor tool to perform the requested
  operation, scoped to the enrolled unit's primary label only, never any
  secondary label the same unit also registers; `kill` sends a signal
  directly to the pid the supervisor currently reports.
- No forge object, no event, no database table.
- `status`/`audit` only read: the enrolment config, the lease store
  (locally, or via a read-only remote probe when it lives elsewhere), the
  local process/supervisor state, and, for `audit`, the shipped unit
  definitions and what the host actually has installed.

`UNDECIDED:` a mutating verb's or `kill`'s supervisor operation can
succeed while the follow-up write of its outcome into the lease record
fails — the process is then running unattributed in the ledger, with only
a stderr warning and no change to the exit code.

