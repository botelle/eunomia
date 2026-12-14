# `config/hosts.conf` — one reviewed row per host

*Plan 0257. The first of a sequence: it adds the file and its reader, and
moves the one limit eunomia already enforces (`fleet-sim`'s simulator cap)
onto it. It changes where no job runs — see the plan's §5 for what follows.*

## What this is

`config/hosts.conf` names every machine that takes fleet work, and how much
of each **kind** it takes at once:

```
host: <name> [xcode=<n>] [ci=<n>] [ci-linux=<n>] [sims=<n>]
```

- `xcode` — jobs that run `xcodebuild` or a simulator.
- `ci` — host-mode jobs with no Xcode.
- `ci-linux` — jobs in a Linux container.
- `sims` — simulators that may be booted on the host at once.

A key that is absent means 0: the host takes none of that. A row with no
keys at all is refused — a host that takes nothing has no row.

`bin/fleet-hosts` is the only parser of this file:

```
fleet-hosts list              # one line per host, zeros included, file order
fleet-hosts limit <host> <key>  # the number, 0 for a host with no row
fleet-hosts check             # exit 0, or every fault with its line number
fleet-hosts set <host> <kind> <n>   # the owner's limit (plan 0286)
fleet-hosts unset <host> <kind>     # back to this file's value
```

**This file is the enrolment list and each limit's starting value.** The value
the owner sets with `fleet-hosts set` overrides it at once, through `fleet.db`
and not by a pull request (ADR-0035); `unset` returns to the value written here. Enrolling a host
is still a reviewed row. See [`host-limits.md`](host-limits.md).

A limit is never an environment variable. `FLEET_HOSTS_CONF` exists only
to move the file for tests.

*ADR-0035 (2026-12-05): the owner sets each host's limits directly with
`fleet-hosts set` (plan 0286), and every fleet process can run on any host with
the capability it needs. A change to the value in this file is a pull request
to `main`, because `main` is protected and the file is read from the checkout
the program runs from. Editing a pin's copy by hand makes the pin dirty, and
`bin/fleet-pin-advance` refuses to advance a dirty pin, so that edit stops
that pin.*

## Who enforces what, today

Only `sims` has a tool behind it: `bin/fleet-sim boot` reads the local
host's `sims` value through `bin/fleet-hosts` instead of a fixed constant,
and refuses — naming the host and this file — when there is no row, or the
row has no `sims` key. It does not fall back to any default.

`xcode`, `ci` and `ci-linux` are **declared here but not yet enforced by
anything**. They exist so a reviewed number is on record before the runners
and builds that will read it are built; the plan's handoff (§5) lists the
steps, in order, that give each of them a reader.

## Why a row, never a fallback

A machine takes fleet work because a reviewed row in this file says so. An
unlisted host, or a key absent from its row, answers `0` — never 3, never
any other default — the same way `fleet-svc` refuses an unenrolled service
rather than passing a mutating verb through. A fallback would let a machine
nobody listed take work nobody reviewed.

## What this file deliberately does not say

No addresses, no ssh names, no operating systems, no users, no labels.
Nothing here reads them, and a field with no reader goes stale the first
time the machine changes — the plans that need one add it with its reader.
One host runs no Forgejo runner and has no row here for the opposite
reason: its own runner predates kinds and has one capacity for every label,
which three separate numbers cannot express; its limit stays where that
runner's configuration already lives until a later plan retires it.
