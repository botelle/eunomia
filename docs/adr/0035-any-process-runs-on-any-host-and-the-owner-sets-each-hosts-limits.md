# ADR-0035 — Any fleet process can run on any host, and the owner sets each host's limits directly

- **Status:** Accepted
- **Date:** 2026-12-05
- **Deciders:** the operator (owner/merger)
- **Amends:** plan 0257, which made "enrolling a host or changing a limit … a reviewed pull request, never an environment variable" (`config/hosts.conf`'s header, `docs/hosts.md`). The pull-request half is replaced by §2. The environment-variable half stays (§3)
- **Spec-impact:** none (`SPEC.md` names no host)
- **Relates:** plan 0257 (`config/hosts.conf`, `bin/fleet-hosts`), operator/infra plan 0028 (buildhost's runners for each kind), plan 0068 (`bin/fleet-config`, the one-writer pattern §2 follows), `docs/diagrams/plan-dispatch-flow.svg` (which host runs each step today)

## Context

Most fleet work names a host: 209 workflow files say `runs-on: cihost`, and
some jobs need something only cihost has (the signing keychain, the App Store
Connect key, deploy keys, Colima). Plan 0257 put each host's per-kind limits in
a file that changes only by merging a pull request. The owner needs to change a
limit when a host is busy or freed up, without waiting for a merge.

## Decision

**1. Every fleet process can run on any host that has the capability it
needs.** A process asks for a capability (a kind such as `ci`, `xcode` or
`ci-linux`, or a resource such as a model), never a host by name. When a
process can run on only one host because of something stored there (a key, a
keychain, a container runtime, model weights), that is a gap to close, not a
design to keep. Where the process is defined, it says what ties it to that
host, and moving that thing is planned work. New work does not add such a tie
without saying so in its plan.

**2. The owner sets each host's limit for each kind directly. The change
takes effect without a pull request or a merge.** There is one writer, as
plan 0068 set up for `bin/fleet-config`: every change is checked before it is
written, appended to a change log, and recorded as a ledger event that names
who made it. A reader that cannot reach the stored value falls back to the
last value it knew, not to zero and not to unlimited.

**3. A limit is never read from an environment variable.** This is plan
0257's reason, unchanged: an environment that differs between a launchd unit
and a login shell already produced two answers for one setting.

*Until a plan moves the limits behind that writer, `config/hosts.conf` stays
the store, and editing it is still how a limit changes.*
